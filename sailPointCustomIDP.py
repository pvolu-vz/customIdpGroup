from oaaclient.templates import CustomIdPProvider, IdPProviderType
import argparse
from oaaclient.client import OAAClient, OAAClientError
from oaaclient.templates import CustomApplication, OAAPermission, OAAPropertyType
import os
import sys
import requests
import logging
from dotenv import load_dotenv
import json
import time
from collections import deque
from threading import Lock

# Load environment variables from .env file in the same folder as this script
script_dir = os.path.dirname(os.path.abspath(__file__))
dotenv_path = os.path.join(script_dir, '.env')
load_dotenv(dotenv_path)

# Logging setup
def setup_logging(log_level=None):
    """
    Setup logging configuration.
    
    Args:
        log_level (str): Logging level ('INFO' or 'DEBUG'). If None, no file logging is configured.
    """
    if log_level is None:
        # No file logging, only console for high-level messages
        return
    
    # Create log file in the same directory as the script
    log_file = os.path.join(script_dir, 'sailpoint_integration.log')
    
    # Configure logging
    level = logging.DEBUG if log_level.upper() == 'DEBUG' else logging.INFO
    
    # Create file handler
    file_handler = logging.FileHandler(log_file, mode='w')
    file_handler.setLevel(level)
    
    # Create formatter
    formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
    file_handler.setFormatter(formatter)
    
    # Configure root logger
    logger = logging.getLogger()
    logger.setLevel(level)
    logger.addHandler(file_handler)
    
    print(f"Logging enabled: {log_level.upper()} level -> {log_file}")

# Global counter for tracking 401 errors across all API calls
global_401_count = 0
last_cooloff_at = 0  # Track when we last triggered a cooloff

# Rate limiting: SailPoint allows 100 requests per 10 seconds per access token
RATE_LIMIT_REQUESTS = 100
RATE_LIMIT_WINDOW = 10  # seconds
request_timestamps = deque()  # Track timestamps of requests
rate_limit_lock = Lock()  # Thread safety for rate limiting

# Token expiration tracking: SailPoint tokens expire after ~12.5 minutes (749 seconds)
TOKEN_EXPIRATION_SECONDS = 749
TOKEN_REFRESH_BUFFER = 120  # Refresh 2 minutes before expiration (at 10.5 minutes)
current_token = None
token_created_at = 0
token_lock = Lock()  # Thread safety for token operations

def enforce_rate_limit():
    """
    Enforce SailPoint's rate limit of 100 requests per 10 seconds per access token.
    Automatically throttles requests if approaching the limit.
    """
    with rate_limit_lock:
        current_time = time.time()
        
        # Remove timestamps older than the rate limit window
        while request_timestamps and current_time - request_timestamps[0] > RATE_LIMIT_WINDOW:
            request_timestamps.popleft()
        
        # Check if we're at the limit
        if len(request_timestamps) >= RATE_LIMIT_REQUESTS:
            # Calculate how long to wait
            oldest_request = request_timestamps[0]
            wait_time = RATE_LIMIT_WINDOW - (current_time - oldest_request) + 0.1  # Add small buffer
            
            if wait_time > 0:
                logging.info(f"Rate limit approaching ({len(request_timestamps)}/{RATE_LIMIT_REQUESTS} requests). Pausing {wait_time:.1f}s...")
                time.sleep(wait_time)
                
                # Clean up old timestamps after waiting
                current_time = time.time()
                while request_timestamps and current_time - request_timestamps[0] > RATE_LIMIT_WINDOW:
                    request_timestamps.popleft()
        
        # Record this request
        request_timestamps.append(time.time())

def get_fresh_token():
    """
    Get a fresh token, either returning the current one or refreshing if expired.
    Returns the current valid token, refreshing proactively before expiration.
    """
    global current_token, token_created_at
    
    with token_lock:
        current_time = time.time()
        token_age = current_time - token_created_at
        
        # Refresh token if it's close to expiration
        if current_token is None or token_age >= (TOKEN_EXPIRATION_SECONDS - TOKEN_REFRESH_BUFFER):
            if current_token is not None:
                logging.info(f"Token is {token_age/60:.1f} minutes old. Refreshing proactively...")
            
            new_token = get_sailpoint_access_token()
            if new_token:
                current_token = new_token
                token_created_at = time.time()
                if token_age > 0:
                    logging.info(f"New token generated (old token was {token_age/60:.1f} min old)")
                return current_token
            else:
                logging.error(f"Failed to refresh token")
                return current_token  # Return old token as fallback
        
        return current_token

def check_and_apply_cooloff():
    """Check if we need to apply a cool-off period and regenerate token based on 401 error count
    
    Returns:
        str or None: New access token if regenerated, None otherwise
    """
    global global_401_count, last_cooloff_at
    
    # Apply cooloff and regenerate token every 10 401 errors
    cooloff_threshold = 10
    if global_401_count > 0 and global_401_count % cooloff_threshold == 0 and global_401_count != last_cooloff_at:
        # Calculate cooloff time: starts at 3min, increases exponentially, max 10min
        cooloff_multiplier = global_401_count // cooloff_threshold
        cooloff_seconds = min(180 * (1.5 ** (cooloff_multiplier - 1)), 600)  # 3min * 1.5^(n-1), max 10min
        
        last_cooloff_at = global_401_count
        print(f"\n⚠️  COOLOFF: {global_401_count} total 401 errors detected. Cooling off for {cooloff_seconds/60:.1f} minutes...")
        time.sleep(cooloff_seconds)
        print(f"✓ Cooloff complete. Generating new access token...")
        
        # Generate new token
        new_token = get_sailpoint_access_token()
        if new_token:
            print(f"✓ New access token generated. Resuming operations.\n")
            return new_token
        else:
            print(f"✗ Failed to generate new access token.\n")
            return None
    
    return None

# Cache helper functions
def save_cache(data, filename):
    """Save data to cache file in appropriate subfolder"""
    # Determine subfolder based on filename prefix
    if filename.startswith('cache_role_members_'):
        subfolder = 'cache_role_members'
    elif filename.startswith('cache_roles'):
        subfolder = 'cache_roles'
    elif filename.startswith('cache_accounts'):
        subfolder = 'cache_accounts'
    elif filename.startswith('cache_entitlements'):
        subfolder = 'cache_entitlements'
    else:
        subfolder = ''  # No subfolder for unrecognized cache files
    
    # Create full path
    if subfolder:
        cache_dir = os.path.join(script_dir, subfolder)
        os.makedirs(cache_dir, exist_ok=True)
        cache_path = os.path.join(cache_dir, filename)
    else:
        cache_path = os.path.join(script_dir, filename)
    
    with open(cache_path, 'w') as f:
        json.dump(data, f)
    logging.debug(f"Saved cache to {subfolder}/{filename}" if subfolder else f"Saved cache to {filename}")

def load_cache(filename):
    """Load data from cache file if it exists (checks both subfolder and root)"""
    # Determine subfolder based on filename prefix
    if filename.startswith('cache_role_members_'):
        subfolder = 'cache_role_members'
    elif filename.startswith('cache_roles'):
        subfolder = 'cache_roles'
    elif filename.startswith('cache_accounts'):
        subfolder = 'cache_accounts'
    elif filename.startswith('cache_entitlements'):
        subfolder = 'cache_entitlements'
    else:
        subfolder = ''
    
    # Try subfolder first
    if subfolder:
        cache_path = os.path.join(script_dir, subfolder, filename)
        if os.path.exists(cache_path):
            with open(cache_path, 'r') as f:
                data = json.load(f)
            logging.info(f"Loaded from cache: {subfolder}/{filename}")
            return data
    
    # Fall back to root directory for backward compatibility
    cache_path = os.path.join(script_dir, filename)
    if os.path.exists(cache_path):
        with open(cache_path, 'r') as f:
            data = json.load(f)
        logging.info(f"Loaded from cache: {filename}")
        return data
    
    return None

# Connect to Veza
def connect_to_veza():
    veza_url = os.getenv('VEZA_URL')
    veza_api_key = os.getenv('VEZA_API_KEY')
    if None in (veza_url, veza_api_key):
        print("Unable to find all environment variables")
        sys.exit(1)

    return OAAClient(url=veza_url, api_key=veza_api_key)

#SailPoint access token retrieval
def get_sailpoint_access_token():
    data = {
        "grant_type": "client_credentials",
        "client_id": os.getenv('SAILPOINT_CLIENT_ID'),
        "client_secret": os.getenv('SAILPOINT_CLIENT_SECRET'),
    }
    
    try:
        response = requests.post(
            os.getenv('SAILPOINT_URL') + "/oauth/token",
            data=data,
            headers={
            "Content-Type": "application/x-www-form-urlencoded"
            }
        )
        response.raise_for_status()
        token = response.json().get("access_token")
        return token
    except Exception as e:
        print(f"ERROR: Failed to obtain SailPoint access token: {e}")
        return None

#Retrieve Roles and Its entitlements
def get_sailpoint_roles(token, role_id=None, use_cache=True):
    """
    Retrieve SailPoint roles with pagination support.
    
    Args:
        token (str): SailPoint access token
        role_id (str, optional): Filter by specific role ID
        use_cache (bool): If True, use cached data if available
        
    Returns:
        list: List of roles or None if error occurs
    """
    cache_file = 'cache_roles.json'
    
    # Try to load from cache (only if not filtering by specific role)
    if use_cache and not role_id:
        cached_data = load_cache(cache_file)
        if cached_data:
            return cached_data
    
    base_url = f"{os.getenv('SAILPOINT_URL')}/v2025/roles"
    
    headers = {
        'Authorization': f'Bearer {token}'
    }
    
    # If filtering by specific role_id, no pagination needed
    if role_id:
        url = f'{base_url}?filters=id eq "{role_id}"'
        try:
            enforce_rate_limit()  # Enforce rate limiting
            response = requests.get(url, headers=headers)
            response.raise_for_status()
            roles = response.json()
            return roles
        except Exception as e:
            print(f"ERROR: Failed to retrieve SailPoint role: {e}")
            return None
    
    # Paginate through all roles
    all_roles = []
    offset = 0
    limit = 250  # SailPoint default/max limit per page
    
    try:
        # First request with count=true to get total count
        url = f'{base_url}?count=true&limit={limit}&offset={offset}'
        enforce_rate_limit()  # Enforce rate limiting
        response = requests.get(url, headers=headers)
        response.raise_for_status()
        
        roles = response.json()
        all_roles.extend(roles)
        
        # Get total count from header
        total_count = response.headers.get('X-Total-Count')
        if total_count:
            total_count = int(total_count)
            print(f"Retrieving {total_count} roles...")
            
            # Fetch remaining pages
            while len(all_roles) < total_count:
                offset += limit
                url = f'{base_url}?limit={limit}&offset={offset}'
                
                enforce_rate_limit()  # Enforce rate limiting
                response = requests.get(url, headers=headers)
                response.raise_for_status()
                
                roles = response.json()
                if not roles:  # No more roles
                    break
                    
                all_roles.extend(roles)
        
        # Save to cache file (only if not filtering by specific role)
        if use_cache and not role_id:
            save_cache(all_roles, cache_file)
        
        return all_roles
        
    except Exception as e:
        print(f"ERROR: Failed to retrieve SailPoint roles: {e}")
        return None

def get_role_members(token, role_id, max_retries=3, base_delay=1, use_cache=True):
    """
    Retrieve members (assigned identities) of a specific role with pagination and retry logic.
    
    Args:
        token (str): SailPoint access token
        role_id (str): Role ID
        max_retries (int): Maximum number of retry attempts
        base_delay (float): Base delay in seconds for exponential backoff
        use_cache (bool): If True, use cached data if available
        
    Returns:
        list: List of identity members or None if error occurs
    """
    global global_401_count
    
    cache_file = f'cache_role_members_{role_id}.json'
    
    # Try to load from cache
    if use_cache:
        cached_data = load_cache(cache_file)
        if cached_data:
            return cached_data
    
    base_url = f"{os.getenv('SAILPOINT_URL')}/v2025/roles/{role_id}/assigned-identities"
    
    # Get fresh token (auto-refreshes if needed)
    token = get_fresh_token()
    headers = {
        'Authorization': f'Bearer {token}'
    }
    
    all_members = []
    offset = 0
    limit = 250  # SailPoint default/max limit per page
    unauthorized_count = 0  # Track 401 errors
    
    try:
        # First request with count=true to get total count
        url = f'{base_url}?count=true&limit={limit}&offset={offset}'
        
        for attempt in range(max_retries):
            try:
                enforce_rate_limit()  # Enforce rate limiting before each request
                response = requests.get(url, headers=headers, timeout=30)
                
                # Handle 401 Unauthorized specifically
                if response.status_code == 401:
                    unauthorized_count += 1
                    global_401_count += 1
                    
                    # Check if we need a cooloff period and get new token if generated
                    cooloff_token = check_and_apply_cooloff()
                    if cooloff_token:
                        headers['Authorization'] = f'Bearer {cooloff_token}'
                    
                    if attempt < max_retries - 1:
                        delay = base_delay * (2 ** attempt)  # Exponential backoff
                        logging.warning(f"401 Unauthorized for role {role_id}, pausing {delay}s... (attempt {attempt + 1}/{max_retries}) [Total 401s: {global_401_count}]")
                        time.sleep(delay)
                        # Get fresh token if not already refreshed by cooloff
                        if not cooloff_token:
                            new_token = get_fresh_token()
                            if new_token:
                                headers['Authorization'] = f'Bearer {new_token}'
                            else:
                                print(f"ERROR: Failed to refresh token for role {role_id}")
                                return None
                        continue
                    else:
                        print(f"ERROR: Too many 401 errors for role {role_id} after {max_retries} attempts. Token may be invalid.")
                        return None
                
                response.raise_for_status()
                members = response.json()
                all_members.extend(members)
                
                # Get total count from header
                total_count = response.headers.get('X-Total-Count')
                if total_count:
                    total_count = int(total_count)
                    
                    # Fetch remaining pages
                    while len(all_members) < total_count:
                        offset += limit
                        url = f'{base_url}?limit={limit}&offset={offset}'
                        
                        # Handle 401 in pagination
                        page_attempt = 0
                        while page_attempt < max_retries:
                            enforce_rate_limit()  # Enforce rate limiting
                            response = requests.get(url, headers=headers, timeout=30)
                            
                            if response.status_code == 401:
                                unauthorized_count += 1
                                global_401_count += 1
                                
                                # Check if we need a cooloff period and get new token if generated
                                cooloff_token = check_and_apply_cooloff()
                                if cooloff_token:
                                    headers['Authorization'] = f'Bearer {cooloff_token}'
                                
                                if page_attempt < max_retries - 1:
                                    delay = base_delay * (2 ** page_attempt)
                                    logging.warning(f"401 Unauthorized (pagination), pausing {delay}s... (attempt {page_attempt + 1}/{max_retries}) [Total 401s: {global_401_count}]")
                                    time.sleep(delay)
                                    # Get fresh token if not already refreshed by cooloff
                                    if not cooloff_token:
                                        new_token = get_fresh_token()
                                        if new_token:
                                            headers['Authorization'] = f'Bearer {new_token}'
                                        else:
                                            print(f"ERROR: Failed to refresh token during pagination")
                                            return None
                                    page_attempt += 1
                                    continue
                                else:
                                    print(f"ERROR: Too many 401 errors during pagination after {max_retries} attempts")
                                    return None
                            
                            response.raise_for_status()
                            break  # Success, exit retry loop
                        
                        members = response.json()
                        if not members:  # No more members
                            break
                        
                        all_members.extend(members)
                
                # Save to cache file
                if use_cache:
                    save_cache(all_members, cache_file)
                
                if unauthorized_count > 0:
                    logging.info(f"Recovered from {unauthorized_count} 401 error(s) for role {role_id}")
                
                return all_members
                
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
                if attempt < max_retries - 1:
                    delay = base_delay * (2 ** attempt)  # Exponential backoff
                    print(f"  Connection error, retrying in {delay}s... (attempt {attempt + 1}/{max_retries})")
                    time.sleep(delay)
                else:
                    print(f"ERROR: Failed to retrieve role members for {role_id} after {max_retries} attempts: {e}")
                    return None
            except requests.exceptions.HTTPError as e:
                # Catch other HTTP errors that aren't 401
                if e.response.status_code != 401:  # 401 already handled above
                    print(f"ERROR: HTTP {e.response.status_code} error for role {role_id}: {e}")
                    return None
            except Exception as e:
                print(f"ERROR: Failed to retrieve role members for {role_id}: {e}")
                return None
                
    except Exception as e:
        print(f"ERROR: Failed to retrieve role members for {role_id}: {e}")
        return None

def get_identity_accounts(token, identity_id):
    """
    Retrieve accounts for a specific identity.
    
    Args:
        token (str): SailPoint access token
        identity_id (str): Identity ID
        
    Returns:
        list: List of accounts or None if error occurs
    """
    url = f"{os.getenv('SAILPOINT_URL')}/v2025/accounts?filters=identityId eq \"{identity_id}\""
    
    headers = {
        'Authorization': f'Bearer {token}'
    }
    
    try:
        enforce_rate_limit()  # Enforce rate limiting
        response = requests.get(url, headers=headers)
        response.raise_for_status()
        accounts = response.json()
        return accounts
    except Exception as e:
        print(f"ERROR: Failed to retrieve accounts for identity {identity_id}: {e}")
        return None

def get_all_accounts(token, use_cache=True):
    """
    Retrieve all accounts with pagination.
    
    Args:
        token (str): SailPoint access token
        use_cache (bool): If True, use cached data if available
        
    Returns:
        dict: Dictionary mapping identity_id -> list of accounts
    """
    cache_file = 'cache_accounts.json'
    
    # Try to load from cache
    if use_cache:
        cached_data = load_cache(cache_file)
        if cached_data:
            return cached_data
    
    base_url = f"{os.getenv('SAILPOINT_URL')}/v2025/accounts"
    
    headers = {
        'Authorization': f'Bearer {token}'
    }
    
    accounts_by_identity = {}  # identity_id -> list of accounts
    
    # Paginate through all accounts
    all_accounts = []
    offset = 0
    limit = 250  # SailPoint default/max limit per page
    
    try:
        # First request with count=true to get total count
        url = f'{base_url}?count=true&limit={limit}&offset={offset}'
            
        enforce_rate_limit()  # Enforce rate limiting
        response = requests.get(url, headers=headers)
        response.raise_for_status()
        
        accounts = response.json()
        all_accounts.extend(accounts)
        
        # Get total count from header
        total_count = response.headers.get('X-Total-Count')
        if total_count:
            total_count = int(total_count)
            print(f"Caching {total_count} accounts...")
            
            # Fetch remaining pages
            while len(all_accounts) < total_count:
                offset += limit
                url = f'{base_url}?limit={limit}&offset={offset}'
                
                enforce_rate_limit()  # Enforce rate limiting
                response = requests.get(url, headers=headers)
                response.raise_for_status()
                
                accounts = response.json()
                if not accounts:  # No more accounts
                    break
                    
                all_accounts.extend(accounts)
        
        # Build lookup dictionary by identity ID
        for account in all_accounts:
            identity_id = account.get('identityId')
            if identity_id:
                if identity_id not in accounts_by_identity:
                    accounts_by_identity[identity_id] = []
                accounts_by_identity[identity_id].append(account)
        
        print(f"Cached {len(all_accounts)} accounts for {len(accounts_by_identity)} identities")
        
        # Save to cache file
        if use_cache:
            save_cache(accounts_by_identity, cache_file)
        
        return accounts_by_identity
        
    except Exception as e:
        print(f"ERROR: Failed to retrieve accounts: {e}")
        return {}

def get_all_entitlements(token, source_id=None, use_cache=True):
    """
    Retrieve all entitlements with pagination, optionally filtered by source.
    
    Args:
        token (str): SailPoint access token
        source_id (str, optional): Filter by source ID (e.g., Active Directory source)
        use_cache (bool): If True, use cached data if available
        
    Returns:
        dict: Dictionary of entitlements keyed by DN (value) and entitlement_id
    """
    cache_file = f'cache_entitlements_{source_id if source_id else "all"}.json'
    
    # Try to load from cache
    if use_cache:
        cached_data = load_cache(cache_file)
        if cached_data:
            return cached_data.get('by_id', {}), cached_data.get('by_dn', {})
    
    base_url = f"{os.getenv('SAILPOINT_URL')}/v2025/entitlements"
    
    headers = {
        'Authorization': f'Bearer {token}'
    }
    
    entitlements_by_dn = {}  # DN -> entitlement details
    entitlements_by_id = {}  # entitlement_id -> entitlement details
    
    # Paginate through all entitlements
    all_entitlements = []
    offset = 0
    limit = 250  # SailPoint default/max limit per page
    
    try:
        # Build URL with optional filter
        if source_id:
            filter_param = f'filters=source.id eq "{source_id}"'
        else:
            filter_param = ''
        
        # First request with count=true to get total count
        url = f'{base_url}?count=true&limit={limit}&offset={offset}'
        if filter_param:
            url += f'&{filter_param}'
            
        enforce_rate_limit()  # Enforce rate limiting
        response = requests.get(url, headers=headers)
        response.raise_for_status()
        
        entitlements = response.json()
        all_entitlements.extend(entitlements)
        
        # Get total count from header
        total_count = response.headers.get('X-Total-Count')
        if total_count:
            total_count = int(total_count)
            print(f"Caching {total_count} entitlements...")
            
            # Fetch remaining pages
            while len(all_entitlements) < total_count:
                offset += limit
                url = f'{base_url}?limit={limit}&offset={offset}'
                if filter_param:
                    url += f'&{filter_param}'
                
                enforce_rate_limit()  # Enforce rate limiting
                response = requests.get(url, headers=headers)
                response.raise_for_status()
                
                entitlements = response.json()
                if not entitlements:  # No more entitlements
                    break
                    
                all_entitlements.extend(entitlements)
        
        # Build lookup dictionaries
        for ent in all_entitlements:
            ent_id = ent.get('id')
            ent_dn = ent.get('value')
            
            if ent_id:
                entitlements_by_id[ent_id] = ent
            if ent_dn:
                entitlements_by_dn[ent_dn] = ent
        
        print(f"Cached {len(entitlements_by_id)} entitlements")
        
        # Save to cache file
        if use_cache:
            save_cache({'by_id': entitlements_by_id, 'by_dn': entitlements_by_dn}, cache_file)
        
        return entitlements_by_id, entitlements_by_dn
        
    except Exception as e:
        print(f"ERROR: Failed to retrieve entitlements: {e}")
        return {}, {}

def build_sailpoint_idp(token, limit=None, bulk_cache_entitlements=True, ad_source_id="682579a850cb49dfb37f9b3cfc63d465", use_cache=True, domain="customer.identitynow.com", provider_name="SailPoint"):
    """
    Build the SailPoint IdP structure by mapping Entitlements -> Roles -> Identities.
    Entitlements become groups, Roles become app assignments.
    
    Args:
        token (str): SailPoint access token
        limit (int, optional): Limit the number of roles to process (for testing)
        bulk_cache_entitlements (bool): If True, cache all AD entitlements upfront
        ad_source_id (str): Active Directory source ID for filtering entitlements
        use_cache (bool): If True, use cached data files if available
        domain (str): Domain name for the IdP provider
        provider_name (str): Name for the IdP provider
        
    Returns:
        CustomIdPProvider: Populated IdP provider object
    """
    # Create IdP Provider
    idp = CustomIdPProvider(
        name=provider_name,
        idp_type="SailPoint",
        domain=domain
    )

    # Define custom properties
    idp.property_definitions.define_app_assignment_property("Assignment", OAAPropertyType.STRING)
    idp.property_definitions.define_app_assignment_property("Origin", OAAPropertyType.STRING)

    #define group properties
    idp.property_definitions.define_group_property("GroupScope", OAAPropertyType.STRING)
    idp.property_definitions.define_group_property("GroupType", OAAPropertyType.STRING)
    
    # Bulk cache all accounts upfront
    print("\n[1/5] Caching accounts...")
    logging.info("Bulk caching all accounts...")
    accounts_by_identity = get_all_accounts(token, use_cache=use_cache)
    logging.info(f"Cached accounts for {len(accounts_by_identity)} identities")
    
    # Bulk cache all Active Directory entitlements upfront
    if bulk_cache_entitlements:
        print("[2/5] Caching entitlements...")
        logging.info("Bulk caching Active Directory entitlements...")
        entitlements_by_id, entitlements_by_dn = get_all_entitlements(token, source_id=ad_source_id, use_cache=use_cache)
        logging.info(f"Cached {len(entitlements_by_id)} entitlements")
    else:
        print("ERROR: Non-bulk caching not implemented for this approach")
        logging.error("Non-bulk caching not implemented")
        return idp
    
    # Get all roles to build role-to-entitlement mapping
    print("[3/5] Retrieving roles...")
    logging.info("Retrieving SailPoint roles...")
    roles = get_sailpoint_roles(token, use_cache=use_cache)
    
    if not roles:
        print("ERROR: No roles found or error occurred")
        logging.error("No roles found or error occurred")
        return idp
    
    # Apply limit if specified (for testing)
    if limit:
        roles = roles[:limit]
        logging.info(f"Limited to {len(roles)} role(s) for testing")
    
    logging.info(f"Processing {len(roles)} roles...")
    
    # Track data structures
    users_dict = {}  # Track users by ID
    accounts_cache = accounts_by_identity.copy()  # Use bulk cached accounts
    entitlement_to_roles = {}  # entitlement_id -> list of role dicts
    entitlement_to_users = {}  # entitlement_id -> set of user_ids (from roles)
    apps_added = {}  # Track apps by source name
    groups_added = {}  # Track groups by entitlement DN
    
    # Build entitlement-to-role mapping
    logging.debug("Building entitlement-to-role mapping...")
    for role in roles:
        role_id = role.get('id')
        role_name = role.get('name')
        entitlements = role.get('entitlements', [])
        
        for entitlement in entitlements:
            ent_id = entitlement.get('id')
            
            if ent_id not in entitlement_to_roles:
                entitlement_to_roles[ent_id] = []
            
            entitlement_to_roles[ent_id].append({
                'id': role_id,
                'name': role_name
            })
    
    # Get role members and build entitlement-to-user mapping
    print("[4/5] Processing role memberships...")
    logging.info("Building entitlement-to-user mapping from role memberships...")
    total_roles = len(roles)
    for idx, role in enumerate(roles, 1):
        role_id = role.get('id')
        role_name = role.get('name')
        entitlements = role.get('entitlements', [])
        
        # Print progress every 10 roles or for first/last
        if idx == 1 or idx == total_roles or idx % 10 == 0:
            print(f"  Progress: {idx}/{total_roles} roles processed")
        logging.debug(f"[{idx}/{total_roles}] Processing role: {role_name}")
        
        # Get role members with retry logic
        members = get_role_members(token, role_id, max_retries=3, base_delay=1, use_cache=use_cache)
        
        # Add a small delay between API calls to avoid rate limiting
        # Adjust this value based on your API's rate limits
        time.sleep(0.2)  # 200ms delay between calls
        
        if members:
            for member in members:
                member_id = member.get('id')
                member_name = member.get('name')
                member_email = member.get('email')
                
                # Add user if not already added
                if member_id not in users_dict:
                    user = idp.add_user(
                        name=member_name,
                        full_name=member_name,
                        email=member_email,
                        identity=member_id
                    )
                    user.set_source_identity(
                        identity=member_email,
                        provider_type=IdPProviderType.ANY
                    )
                    users_dict[member_id] = user
                    
                    # Check if accounts are already cached
                    if member_id not in accounts_cache:
                        accounts_cache[member_id] = []
                
                # Map user to all entitlements granted by this role
                for entitlement in entitlements:
                    ent_id = entitlement.get('id')
                    
                    if ent_id not in entitlement_to_users:
                        entitlement_to_users[ent_id] = set()
                    
                    entitlement_to_users[ent_id].add(member_id)
    
    # Track which users have been added to which groups (user_id -> set(group_dn))
    user_group_memberships = {}
    
    # Create groups for entitlements and add role app assignments
    print("[5/5] Creating groups and assignments...")
    logging.info("Creating groups for entitlements...")
    for ent_id, ent_details in entitlements_by_id.items():
        ent_dn = ent_details.get('value')
        ent_name = ent_details.get('name')
        ent_groupScope = ent_details.get('attributes', {}).get('GroupScope')
        ent_groupType = ent_details.get('attributes', {}).get('GroupType')
        source = ent_details.get('source', {})
        source_name = source.get('name')
        
        if not source_name or not ent_dn:
            continue
        
        # Create app for source if not exists
        if source_name not in apps_added:
            try:
                app = idp.add_app(id=source_name, name=source_name)
                apps_added[source_name] = source_name
            except Exception as e:
                continue
        
        # Create group for this entitlement
        try:
            group = idp.add_group(
                name=ent_name,
                full_name=ent_name,
                identity=ent_dn
            )
            group.set_source_identity(
                identity=group.identity,
                provider_type=IdPProviderType.ANY
            )
            group.set_property("GroupScope", ent_groupScope)
            group.set_property("GroupType", ent_groupType)
            groups_added[ent_dn] = group
        except Exception as e:
            logging.warning(f"Could not create group for entitlement {ent_name}: {e}")
            continue
        
        # Add role app assignments to this entitlement group
        # Use role name as ID so the same assignment can be shared across groups
        roles_granting_entitlement = entitlement_to_roles.get(ent_id, [])
        for role_info in roles_granting_entitlement:
            try:
                # Use role name as both ID and name - this allows multiple groups
                # to share the same app assignment
                group.add_app_assignment(
                    id=role_info['name'],
                    name=role_info['name'],
                    app_id=source_name
                )
            except Exception as e:
                # Assignment might already exist for this group, skip
                pass
        
        # Add users to this entitlement group (from role memberships)
        users_with_entitlement = entitlement_to_users.get(ent_id, set())
        for user_id in users_with_entitlement:
            user = users_dict.get(user_id)
            if user:
                # Track membership to prevent duplicates
                if user_id not in user_group_memberships:
                    user_group_memberships[user_id] = set()
                
                if ent_dn not in user_group_memberships[user_id]:
                    try:
                        user.add_groups([ent_dn])
                        user_group_memberships[user_id].add(ent_dn)
                    except Exception as e:
                        pass
    
    # Process direct user entitlements (from memberOf that aren't from roles)
    logging.info("Processing user direct entitlements...")
    direct_assignments_count = 0
    
    # Iterate through ALL accounts, not just users_dict
    for member_id, accounts in accounts_cache.items():
        # Get all entitlement DNs this user has through roles
        user_role_entitlements = set()
        for ent_id, user_set in entitlement_to_users.items():
            if member_id in user_set:
                ent_details = entitlements_by_id.get(ent_id)
                if ent_details:
                    user_role_entitlements.add(ent_details.get('value'))
        
        for account in accounts:
            attributes = account.get('attributes')
            if not attributes:
                continue
            
            member_of = attributes.get('memberOf')
            
            # Handle None or empty memberOf
            if not member_of:
                continue
            
            for group_dn in member_of:
                # Skip if already granted through a role
                if group_dn in user_role_entitlements:
                    continue
                
                # Skip if already added to this group
                if member_id in user_group_memberships and group_dn in user_group_memberships[member_id]:
                    continue
                
                # This is a direct entitlement
                ent_details = entitlements_by_dn.get(group_dn)
                
                if ent_details:
                    # Create user if not already in users_dict
                    if member_id not in users_dict:
                        # Get user details from account
                        user_name = account.get('name', member_id)
                        user_email = f"{user_name}@{idp.domain}"  # Default email
                        
                        user = idp.add_user(
                            name=user_name,
                            full_name=user_name,
                            email=user_email,
                            identity=member_id
                        )
                        user.set_source_identity(
                            identity=user_email,
                            provider_type=IdPProviderType.ANY
                        )
                        users_dict[member_id] = user
                    
                    user = users_dict[member_id]
                    
                    # Group should exist, add user to it
                    if group_dn in groups_added:
                        try:
                            user.add_groups([group_dn])
                            if member_id not in user_group_memberships:
                                user_group_memberships[member_id] = set()
                            user_group_memberships[member_id].add(group_dn)
                            direct_assignments_count += 1
                            
                            # Add direct assignment marker via app assignment
                            source_name = ent_details.get('source', {}).get('name')
                            if source_name:
                                group = groups_added[group_dn]
                                try:
                                    group.add_app_assignment(
                                        id="Direct Assignment",
                                        name="Direct Assignment",
                                        app_id=source_name
                                    )
                                except Exception as e:
                                    pass
                        except Exception as e:
                            pass
                    else:
                        # Create group if it doesn't exist
                        source_name = ent_details.get('source', {}).get('name')
                        ent_name = ent_details.get('name')
                        
                        if source_name:
                            try:
                                group = idp.add_group(
                                    name=ent_name,
                                    full_name=ent_details.get('description', ent_name),
                                    identity=group_dn
                                )
                                group.set_source_identity(
                                    identity=group.identity,
                                    provider_type=IdPProviderType.ANY
                                )
                                group.set_property("GroupScope", ent_groupScope)
                                group.set_property("GroupType", ent_groupType)
                                groups_added[group_dn] = group
                                user.add_groups([group_dn])
                                if member_id not in user_group_memberships:
                                    user_group_memberships[member_id] = set()
                                user_group_memberships[member_id].add(group_dn)
                                #direct_assignments_count += 1
                                
                                # Add direct assignment marker via app assignment
                                try:
                                    group.add_app_assignment(
                                        id="Direct Assignment",
                                        name="Direct Assignment",
                                        app_id=source_name
                                    ) 
                                except Exception as e:
                                    pass
                            except Exception as e:
                                pass
    
    logging.info(f"Added {direct_assignments_count} direct entitlement assignments")
    print(f"\n✓ Build complete: {len(idp.users)} users, {len(idp.groups)} groups, {len(idp.apps)} apps")
    logging.info(f"Build complete: {len(idp.users)} users, {len(idp.groups)} groups, {len(idp.apps)} apps")
    
    return idp


def main():
    global current_token, token_created_at
    
    # Setup argument parser
    parser = argparse.ArgumentParser(
        description='SailPoint to Veza Integration - Push SailPoint identities, roles, and entitlements to Veza',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='''
Examples:
  # Run with default settings (use cache, no limit)
  python3 customApp_entitlementAsGroup.py
  
  # Force fresh data pull (no cache)
  python3 customApp_entitlementAsGroup.py --use-cache False
  
  # Test with limited roles and no bulk caching
  python3 customApp_entitlementAsGroup.py --limit 10 --bulk-cache False
  
  # Full run with custom AD source and domain
  python3 customApp_entitlementAsGroup.py --ad-source-id "abc123" --domain "mycompany.identitynow.com"
        ''')
    
    parser.add_argument('--limit', type=int, default=None,
                        help='Limit the number of roles to process (default: None - process all roles). Useful for testing.')
    
    parser.add_argument('--bulk-cache', type=lambda x: x.lower() in ['true', '1', 'yes'],
                        default=True,
                        help='Cache all AD entitlements upfront (default: True). Set to False to disable bulk caching.')
    
    parser.add_argument('--use-cache', type=lambda x: x.lower() in ['true', '1', 'yes'],
                        default=True,
                        help='Use cached data files if available (default: True). Set to False to force fresh API calls.')
    
    parser.add_argument('--ad-source-id', type=str,
                        default='682579a850cb49dfb37f9b3cfc63d465',
                        help='Active Directory source ID for filtering entitlements (default: 682579a850cb49dfb37f9b3cfc63d465)')
    
    parser.add_argument('--domain', type=str,
                        default='customer.identitynow.com',
                        help='Domain name for the IdP provider (default: customer.identitynow.com)')
    
    parser.add_argument('--provider-name', type=str,
                        default='SailPoint',
                        help='Name for the Veza provider (default: SailPoint)')
    
    parser.add_argument('--save-json', type=lambda x: x.lower() in ['true', '1', 'yes'],
                        default=False,
                        help='Save JSON payload to file before pushing to Veza (default: False)')
    
    parser.add_argument('--log', type=str, choices=['INFO', 'DEBUG'], default=None,
                        help='Enable file logging with specified level: INFO (top-level operations) or DEBUG (detailed trace). If not specified, no log file is created.')
    
    args = parser.parse_args()
    
    # Setup logging if requested
    setup_logging(args.log)
    
    # Print configuration
    print("Configuration:")
    print(f"  Provider Name: {args.provider_name}")
    print(f"  Domain: {args.domain}")
    print(f"  AD Source ID: {args.ad_source_id}")
    print(f"  Use Cache: {args.use_cache}")
    print(f"  Bulk Cache: {args.bulk_cache}")
    print(f"  Role Limit: {args.limit if args.limit else 'None (all roles)'}")
    print(f"  Save JSON: {args.save_json}")
    print(f"  Log Level: {args.log if args.log else 'Disabled'}")
    print()
    
    # Log configuration details
    if args.log:
        logging.info(f"Configuration: provider={args.provider_name}, domain={args.domain}, ad_source={args.ad_source_id}, cache={args.use_cache}, bulk_cache={args.bulk_cache}, limit={args.limit}")
    
    # Get SailPoint access token
    print("Obtaining SailPoint access token...")
    token = get_sailpoint_access_token()
    if not token:
        print("ERROR: Failed to obtain SailPoint access token")
        sys.exit(1)
    
    # Initialize token tracking
    current_token = token
    token_created_at = time.time()
    
    print(f"Rate limit: {RATE_LIMIT_REQUESTS} requests per {RATE_LIMIT_WINDOW} seconds")
    print(f"Token auto-refresh: Every {(TOKEN_EXPIRATION_SECONDS - TOKEN_REFRESH_BUFFER)/60:.1f} minutes")
    
    # Build IdP structure from SailPoint data
    idpProvider = build_sailpoint_idp(
        token=token,
        limit=args.limit,
        bulk_cache_entitlements=args.bulk_cache,
        ad_source_id=args.ad_source_id,
        use_cache=args.use_cache,
        domain=args.domain,
        provider_name=args.provider_name
    )
    
    # Push data to Veza
    print("\n" + "="*60)
    print("Pushing Data to Veza")
    print("="*60)
    veza_con = connect_to_veza()
    provider = veza_con.get_provider(args.provider_name)
    if provider:
        print("-- Found existing provider")
    else:
        print(f"++ Creating Provider {args.provider_name}")
        provider = veza_con.create_provider(args.provider_name, "identity_provider")
    print(f"-- Provider: {provider['name']} ({provider['id']})")

    # Push the metadata payload:
    try:
        response = veza_con.push_application(
            args.provider_name,
            data_source_name=f"{idpProvider.name} ({idpProvider.idp_type})",
            application_object=idpProvider,
            save_json=args.save_json
        )
        if response.get("warnings", None):
            print(f"-- Push succeeded with warnings")
            for e in response["warnings"]:
                print(f"Warning during push: {e}")
        else:
            print(f"✅ Push succeeded without warnings")
    except OAAClientError as e:
        print(f"-- Error: {e.error}: {e.message} ({e.status_code})")
        if hasattr(e, "details"):
            for d in e.details:
                print(f"  -- {d}")
    return


if __name__ == '__main__':
    main()

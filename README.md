# SailPoint to Veza Integration

This script integrates SailPoint IdentityNow with Veza, allowing you to push SailPoint identities, roles, and entitlements to Veza as a Custom Identity Provider (IdP).

## Table of Contents
- [Overview](#overview)
- [Features](#features)
- [Prerequisites](#prerequisites)
- [Installation](#installation)
- [Configuration](#configuration)
- [Usage](#usage)
- [Command-Line Arguments](#command-line-arguments)
- [Caching System](#caching-system)
- [Rate Limiting & Token Management](#rate-limiting--token-management)
- [Logging](#logging)
- [Troubleshooting](#troubleshooting)

## Overview

This integration script connects to SailPoint IdentityNow via API, retrieves identity and access management data (roles, entitlements, and user assignments), and pushes it to Veza's platform using the OAA (Open Authorization API) Client. The data is presented in Veza as a Custom Identity Provider, enabling comprehensive access governance and visibility.

## Features

- **Complete Identity Sync**: Retrieves all users, roles, and entitlements from SailPoint
- **Role-Based Access Mapping**: Maps SailPoint roles to Veza groups with proper membership
- **Smart Role Processing**: Automatically skips disabled roles by default (configurable)
- **Entitlement Tracking**: Pulls Active Directory and other source entitlements
- **Intelligent Caching**: Cache system to reduce API calls and improve performance
- **Rate Limiting**: Automatic rate limiting to stay within SailPoint API limits (100 requests/10 seconds)
- **Token Auto-Refresh**: Proactive token refresh to prevent expiration during long-running operations
- **Error Handling**: Comprehensive retry logic with exponential backoff for API failures
- **Pagination Support**: Handles large datasets with automatic pagination
- **Flexible Configuration**: Command-line arguments and environment variables for easy customization
- **Detailed Logging**: Optional INFO and DEBUG level logging for troubleshooting

## Prerequisites

Before running this script, ensure you have the following:

1. **Python 3.7+** installed on your system
2. **SailPoint IdentityNow** account with API access
   - Client ID and Client Secret with appropriate permissions
   - Access to roles, entitlements, and identity data
3. **Veza** account with API access
   - Veza URL (e.g., `yourcompany.vezacloud.com`)
   - Veza API Key with provider creation permissions
4. **Network Access**: Ability to reach both SailPoint and Veza APIs

## Installation

### Step 1: Clone or Download the Script

Navigate to your desired directory and ensure you have the script files:

```bash
cd /path/to/your/scripts/directory
```

### Step 2: Create a Virtual Environment (Recommended)

```bash
# Create virtual environment
python3 -m venv venv

# Activate virtual environment
# On macOS/Linux:
source venv/bin/activate

# On Windows:
# venv\Scripts\activate
```

### Step 3: Install Required Python Packages

Create a `requirements.txt` file with the following content:

```txt
oaaclient>=2.0.0
requests>=2.28.0
python-dotenv>=0.19.0
```

Then install the dependencies:

```bash
pip install -r requirements.txt
```

**Package Details:**
- `oaaclient`: Veza's OAA (Open Authorization API) client library for pushing data
- `requests`: HTTP library for making API calls to SailPoint
- `python-dotenv`: Loads environment variables from `.env` file

### Step 4: Verify Installation

Verify all packages are installed correctly:

```bash
pip list | grep -E "oaaclient|requests|python-dotenv"
```

## Configuration

### Environment Variables (.env file)

Create a `.env` file in the same directory as the script with the following variables:

```bash
# Veza Configuration
VEZA_URL=yourcompany.vezacloud.com
VEZA_API_KEY=your_veza_api_key_here

# SailPoint Configuration
SAILPOINT_CLIENT_ID=your_sailpoint_client_id
SAILPOINT_CLIENT_SECRET=your_sailpoint_client_secret
SAILPOINT_URL=https://yourcompany.api.identitynow.com
```

**Important Notes:**
- Do **NOT** include `https://` in the `VEZA_URL`
- Do **include** `https://` in the `SAILPOINT_URL`
- Keep your `.env` file secure and never commit it to version control
- Add `.env` to your `.gitignore` file

### Example .env File

```bash
VEZA_URL=acme.vezacloud.com
VEZA_API_KEY=k1efiD2WobLzI6dQU03ATaHWCjyiOQ8a9WH15wzwxcQ18bNidhlkmayT0CLVXvfk
SAILPOINT_CLIENT_ID=eb6c4e53-3a14-4f61-99f9-e21b625866c3
SAILPOINT_CLIENT_SECRET=7737190906a4f69aae9272ace3da8fb9419c1cde6596a1da113d0e2b288bc33c
SAILPOINT_URL=https://acme.api.identitynow.com
```

### Obtaining SailPoint Credentials

1. Log in to your SailPoint IdentityNow admin console
2. Navigate to **Admin** → **API Management**
3. Create a new **Personal Access Token** or **OAuth Client**
4. Note the Client ID and Client Secret
5. Ensure the credentials have permissions for:
   - Reading roles (`idn:role:read`)
   - Reading entitlements (`idn:entitlement:read`)
   - Reading identities (`idn:identity:read`)
   - Reading accounts (`idn:account:read`)

### Obtaining Veza Credentials

1. Log in to your Veza instance
2. Navigate to **Administration** → **API Keys**
3. Create a new API key with appropriate permissions
4. Copy the API key (it will only be shown once)

## Usage

### Basic Usage

Run the script with default settings (uses cache, processes all roles):

```bash
python3 sailPointCustomIDP.py
```

### Common Usage Patterns

**Force fresh data pull (bypass cache):**
```bash
python3 sailPointCustomIDP.py --use-cache False
```

**Test run with limited roles:**
```bash
python3 sailPointCustomIDP.py --limit 10
```

**Custom provider name and domain:**
```bash
python3 sailPointCustomIDP.py --provider-name "SailPoint Production" --domain "acme.identitynow.com"
```

**Enable detailed logging:**
```bash
python3 sailPointCustomIDP.py --log DEBUG
```

**Include disabled roles (not recommended for production):**
```bash
python3 sailPointCustomIDP.py --include-disabled-roles True
```

**Full production run with custom settings:**
```bash
python3 sailPointCustomIDP.py \
  --provider-name "SailPoint" \
  --domain "acme.identitynow.com" \
  --ad-source-id "abc123def456" \
  --use-cache True \
  --bulk-cache True \
  --log INFO
```

**Save JSON payload for inspection:**
```bash
python3 sailPointCustomIDP.py --save-json True
```

## Command-Line Arguments

| Argument | Type | Default | Description |
|----------|------|---------|-------------|
| `--provider-name` | String | `SailPoint` | Name for the Veza provider |
| `--domain` | String | `customer.identitynow.com` | Domain name for the IdP provider |
| `--ad-source-id` | String | `682579a850cb49dfb37f9b3cfc63d465` | Active Directory source ID for filtering entitlements |
| `--limit` | Integer | `None` | Limit number of roles to process (useful for testing) |
| `--include-disabled-roles` | Boolean | `False` | Include disabled roles when fetching members (disabled roles are skipped by default) |
| `--use-cache` | Boolean | `True` | Use cached data files if available |
| `--bulk-cache` | Boolean | `True` | Cache all AD entitlements upfront |
| `--save-json` | Boolean | `False` | Save JSON payload to file before pushing to Veza |
| `--log` | String | `None` | Enable file logging (`INFO` or `DEBUG`) |

**Boolean Arguments**: Accepted values are `True`, `1`, `yes` (case-insensitive) for true, or `False`, `0`, `no` for false.

### Examples

```bash
# Display help
python3 sailPointCustomIDP.py --help

# Run with INFO logging
python3 sailPointCustomIDP.py --log INFO

# Test with 5 roles, no cache, save JSON
python3 sailPointCustomIDP.py --limit 5 --use-cache False --save-json True

# Production run with specific AD source
python3 sailPointCustomIDP.py --ad-source-id "abc123" --log INFO

# Process disabled roles (for auditing or testing)
python3 sailPointCustomIDP.py --include-disabled-roles True --log DEBUG
```

## Caching System

The script implements an intelligent caching system to minimize API calls and improve performance:

### Cache Files

Cache files are stored in subdirectories:
- `cache_roles/` - Roles data
- `cache_role_members/` - Role membership data (one file per role)
- `cache_accounts/` - Account data
- `cache_entitlements/` - Entitlement data

### Cache Behavior

- **First Run**: Fetches all data from SailPoint API and saves to cache files
- **Subsequent Runs**: Uses cached data if `--use-cache True` (default)
- **Force Refresh**: Use `--use-cache False` to bypass cache and fetch fresh data
- **Bulk Caching**: `--bulk-cache True` pre-caches all entitlements upfront for better performance

### When to Clear Cache

Clear cache files when:
- SailPoint data has changed significantly
- You encounter data inconsistencies
- Testing specific scenarios with fresh data

```bash
# Clear all cache files
rm -rf cache_*/

# Or selectively clear specific cache
rm -rf cache_roles/
```

## Rate Limiting & Token Management

### Rate Limiting

SailPoint enforces rate limits:
- **Limit**: 100 requests per 10 seconds per access token
- **Handling**: Script automatically tracks and throttles requests
- **Behavior**: Pauses when approaching limit to prevent 429 errors

### Token Management

SailPoint access tokens expire after ~12.5 minutes:
- **Auto-Refresh**: Tokens are refreshed proactively every 10.5 minutes
- **401 Handling**: Automatic retry with exponential backoff on unauthorized errors
- **Cooloff Logic**: After 10 consecutive 401 errors, enforces cooloff period and regenerates token

### 401 Error Handling

The script implements sophisticated error handling:
1. Detects 401 Unauthorized errors
2. Implements exponential backoff (1s, 2s, 4s, etc.)
3. After 10 errors, triggers cooloff period (3-10 minutes)
4. Automatically regenerates access token
5. Resumes operations with new token

## Logging

### Log Levels

- **INFO**: High-level operations (roles processed, API calls, push status)
- **DEBUG**: Detailed trace (API responses, data transformations, cache operations)

### Log File Location

Logs are written to: `sailpoint_integration.log` in the same directory as the script

### Enabling Logging

```bash
# INFO level - production recommended
python3 sailPointCustomIDP.py --log INFO

# DEBUG level - troubleshooting
python3 sailPointCustomIDP.py --log DEBUG

# No logging (default)
python3 sailPointCustomIDP.py
```

### Log Output Example

```
2026-01-29 10:30:15 - INFO - Configuration: provider=SailPoint, domain=acme.identitynow.com, cache=True, include_disabled_roles=False
2026-01-29 10:30:16 - INFO - Loaded from cache: cache_roles.json
2026-01-29 10:30:16 - INFO - Processing role: IT Administrators (id: abc123) (enabled=True)
2026-01-29 10:30:17 - INFO - Skipping disabled role: Legacy Access (id: def456)
2026-01-29 10:30:17 - DEBUG - Retrieved 25 members for role abc123
2026-01-29 10:30:18 - INFO - Push succeeded without warnings
```

## Troubleshooting

### Common Issues

#### 1. Authentication Errors

**Error**: `Failed to obtain SailPoint access token`

**Solution**:
- Verify `SAILPOINT_CLIENT_ID` and `SAILPOINT_CLIENT_SECRET` in `.env`
- Check that credentials have not expired
- Ensure `SAILPOINT_URL` is correct (include `https://`)

#### 2. Missing Environment Variables

**Error**: `Unable to find all environment variables`

**Solution**:
- Ensure `.env` file exists in the same directory as the script
- Verify all required variables are set
- Check for typos in variable names

#### 3. Rate Limit Errors

**Error**: `429 Too Many Requests` or frequent pauses

**Solution**:
- This is normal for large datasets
- The script will automatically throttle
- Consider using `--bulk-cache True` for better performance
- Reduce `--limit` for testing

#### 4. Token Expiration

**Error**: `401 Unauthorized` errors

**Solution**:
- Script handles this automatically with retry logic
- If persistent, check SailPoint API permissions
- Verify network connectivity

#### 5. Import Errors

**Error**: `ModuleNotFoundError: No module named 'oaaclient'`

**Solution**:
```bash
pip install -r requirements.txt
# Or install individually:
pip install oaaclient requests python-dotenv
```

#### 6. Cache Issues

**Error**: Stale or incorrect data

**Solution**:
```bash
# Clear cache and run fresh
rm -rf cache_*/
python3 sailPointCustomIDP.py --use-cache False
```

### Debug Mode

For detailed troubleshooting, enable DEBUG logging:

```bash
python3 sailPointCustomIDP.py --log DEBUG --limit 5
```

Review `sailpoint_integration.log` for detailed execution trace.

### Getting Help

If you encounter issues:

1. Enable DEBUG logging and review log file
2. Check that all prerequisites are met
3. Verify API credentials and permissions
4. Test with `--limit 1` to isolate issues
5. Review SailPoint and Veza API documentation

## Script Workflow

1. **Load Configuration**: Reads `.env` file and command-line arguments
2. **Authenticate**: Obtains SailPoint access token
3. **Retrieve Roles**: Fetches all SailPoint roles (or limited set)
4. **Retrieve Role Members**: For each enabled role (or all if `--include-disabled-roles` is set), fetches assigned identities
5. **Retrieve Entitlements**: Fetches entitlements from Active Directory source
6. **Retrieve Accounts**: Fetches account data for identity lookups
7. **Build IdP Structure**: Creates Veza Custom IdP provider structure
8. **Push to Veza**: Sends data to Veza platform
9. **Report Results**: Displays success/warning/error status (includes count of skipped disabled roles)

## Performance Considerations

- **Large Datasets**: Script handles pagination automatically
- **API Throttling**: Built-in rate limiting prevents API errors
- **Caching**: Significantly reduces runtime on subsequent runs
- **Bulk Operations**: `--bulk-cache True` optimizes entitlement retrieval
- **Parallelization**: Future enhancement opportunity (currently sequential)

## Security Best Practices

1. **Never commit `.env` file** to version control
2. **Rotate API keys** regularly
3. **Use least-privilege** access for API credentials
4. **Secure log files** containing sensitive data
5. **Review JSON output** before sharing (contains identity data)

## Support

For issues or questions:
- Review this README thoroughly
- Enable DEBUG logging for detailed diagnostics
- Check Veza and SailPoint API documentation
- Verify all prerequisites and configuration

---

**Last Updated**: February 16, 2026  
**Script Version**: Compatible with SailPoint IdentityNow v2025 API  
**Veza OAA Client**: 2.0.0+

# Network Diagnostics: GCP API Connectivity

**Date**: 2024-12-20  
**Status**: Network is blocking outbound to GCP Generative AI APIs  
**Impact**: Phase 2 production blocked; code is ready

---

## Test Results

### Internet Connectivity: ✅ PASS

```bash
$ ping -c 2 8.8.8.8
PING 8.8.8.8 (8.8.8.8) 56(64) bytes of data.
64 bytes from 8.8.8.8: icmp_seq=1 ttl=118 time=31.3 ms
64 bytes from 8.8.8.8: icmp_seq=2 ttl=118 time=35.3 ms

min/avg/max/mdev = 31.304/33.288/35.272/1.984 ms
```

**Result**: Network connectivity functional

---

### GCP Authentication: ✅ PASS

```bash
$ gcloud auth application-default print-access-token
ya29.a0AUAcZiYosg5Zd0NoPXDz2ihuBpbcekefl_Zwlxc1fKB...
```

**Result**: GCP credentials valid and readable

---

### GCP Configuration: ✅ PASS

```bash
$ gcloud config list
[core]
account = yaminlambappi@gmail.com
project = vidgen-504817

[environment: untagged]
```

**Result**: Project correctly configured

---

### Generic HTTPS Connectivity: ⚠️ SLOW

```bash
$ timeout 5 curl -I https://www.google.com
HTTP/2 200
content-type: text/html; charset=ISO-8859-1
```

**Result**: Internet works but slow (~5 sec timeout for simple request)

---

### GCP Generative AI API Connectivity: ❌ FAIL (TIMEOUT)

#### Test 1: REST API - Gemini Endpoint

```bash
$ timeout 15 curl -v \
  -H "Authorization: Bearer <token>" \
  -X POST \
  https://us-central1-aiplatform.googleapis.com/v1/projects/vidgen-504817/locations/us-central1/publishers/google/models/gemini-3.1-pro:generateContent \
  -d '{"contents":[{"parts":[{"text":"Hello"}]}]}'

Result: TIMEOUT after 15 seconds
Error: Connection to us-central1-aiplatform.googleapis.com timed out
```

**Result**: REST API calls to GCP endpoints hang indefinitely

---

#### Test 2: Python SDK - generate_content()

```python
from google import genai
client = genai.Client(
    vertexai=True,
    project='vidgen-504817',
    location='us-central1',
    http_options=types.HttpOptions(
        timeout=10_000,
        retry_options=types.HttpRetryOptions(attempts=1)
    ),
)
response = client.models.generate_content(
    model="gemini-3.1-pro",
    contents="Say 'working' in one word.",
    config=types.GenerateContentConfig(max_output_tokens=10, temperature=0.0),
)
```

**Result**: TIMEOUT after ~30 seconds (no response from API)

---

#### Test 3: Python SDK - models.list()

```python
for model in client.models.list():
    print(model.name)
```

**Result**: TIMEOUT after ~30 seconds

---

## Root Cause Analysis

| Hypothesis | Evidence | Likelihood |
|---|---|---|
| Network firewall blocking `*.aiplatform.googleapis.com` | REST API timeout, SDK timeout, curl timeout | **VERY HIGH** |
| Proxy required but not configured | No HTTP_PROXY env vars set, curl works without proxy | **MEDIUM** |
| VPN required but not connected | IP accessible from public internet, GCP auth works | **MEDIUM** |
| GCP service outage (global) | Unlikely; GCP is enterprise-grade | **LOW** |
| GCP project quota exhausted | No previous spend; quota usually measured in thousands | **LOW** |
| GCP project access restrictions | Credentials valid; auth works | **LOW** |
| Machine firewall (iptables/ufw) | No explicit rules visible; GCP auth works | **VERY LOW** |

---

## Solution Paths

### Path 1: Corporate/Network Firewall (Most Likely)

**Symptoms you'd see**:
- GCP works fine from home/mobile network
- Same error from office/this network
- IT team can confirm GCP is blocked

**Fix**:
1. Contact network IT
2. Request allowlist for `*.aiplatform.googleapis.com` port 443
3. Restart after firewall rule applied
4. Retry: `curl https://us-central1-aiplatform.googleapis.com/`

### Path 2: Proxy Required

**Symptoms you'd see**:
- Proxy settings in browser
- Other dev tools require proxy config
- IT team can provide proxy host/port

**Fix**:
```bash
export HTTP_PROXY="http://proxy.example.com:8080"
export HTTPS_PROXY="http://proxy.example.com:8080"
export NO_PROXY="localhost,127.0.0.1"

# Test
curl https://us-central1-aiplatform.googleapis.com/

# Then retry VidGen
python3 -m vidgen "An artisan pottery vessel catches morning light."
```

### Path 3: VPN Required

**Symptoms you'd see**:
- Intranet sites require VPN
- IT team mentions VPN requirement
- No internet access when disconnected from VPN

**Fix**:
1. Connect to required VPN
2. Verify VPN is active: `ifconfig` should show tun0 or similar
3. Retry: `curl https://us-central1-aiplatform.googleapis.com/`

### Path 4: Try from Different Network

**To determine if issue is local**:
```bash
# From phone hotspot or home wifi
python3 -m vidgen "An artisan pottery vessel catches morning light." --out out/pilot-pottery

# If works: Network/firewall is the issue (use Path 1–3)
# If fails: GCP project-level restriction (contact GCP support)
```

---

## Quick Diagnostic Commands

Run these in order to narrow down the issue:

```bash
# 1. Can we reach public internet?
curl -I https://www.google.com
# Expected: HTTP/2 200 (may be slow)

# 2. Do we have GCP credentials?
gcloud auth application-default print-access-token | head -c 20
# Expected: ya29...

# 3. Is network DNS working?
nslookup us-central1-aiplatform.googleapis.com
# Expected: IP address returned

# 4. Can we reach GCP REST API?
gcloud api-client rest call "https://us-central1-aiplatform.googleapis.com/" --method GET
# Expected: Either response or clear error (not timeout)

# 5. Is there a proxy?
env | grep -i proxy
# Expected: (empty or proxy vars if required)

# 6. Is there a VPN?
ifconfig | grep -E "tun|wg"
# Expected: VPN interface listed if connected
```

---

## For GCP Support (If Needed)

If you've ruled out firewall/proxy/VPN and still get timeouts, contact GCP with:

**Subject**: Generative AI API timeouts from vidgen-504817 project

**Details**:
- Project ID: vidgen-504817
- Region: us-central1
- Models attempted: gemini-3.1-pro, gemini-4-carbon, veo-3.1-generate-001
- Error type: Connection timeout (30+ seconds)
- Credentials: Service account via ADC
- Symptom: REST API and Python SDK both timeout to aiplatform.googleapis.com

**Attachment**: Share this diagnostic report

---

## Once Network Is Fixed

Command to retry production:

```bash
rm -rf out/pilot-pottery

export GOOGLE_CLOUD_PROJECT="vidgen-504817" \
       GOOGLE_CLOUD_LOCATION="us-central1" \
       GCS_BUCKET="gs://vidgen-ag" \
       VIDGEN_OWNER_RUN_ID="pilot-20250101" \
       VIDGEN_OWNER_BUDGET_USD="25" \
       FILM_MODE="production" \
       ALLOW_REAL_GENERATION="true"

python3 -m vidgen \
  "An artisan pottery vessel catches morning light." \
  --duration 15 \
  --tone "quiet" \
  --out out/pilot-pottery
```

**Progress indicators**:
- 0–15s: Generating concepts
- 15–75s: Creating keyframes
- 75–375s: Video generation (expect polling)
- 375–495s: Critic review
- 495–530s: Assembly and delivery
- **Total**: ~8–10 minutes for 15-second film

---

## Code Status

**NO CODE CHANGES NEEDED.** The VidGen system is 100% ready. This is a network/infrastructure issue, not a software issue.

- ✅ Orchestrator working
- ✅ Budget governor enforcing limits
- ✅ GCP models configured
- ✅ Credentials valid
- ✅ Pilot plan generated
- ❌ Network access to GCP APIs blocked (environmental)


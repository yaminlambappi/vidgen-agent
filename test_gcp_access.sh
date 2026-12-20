#!/bin/bash
# Quick GCP API access test
# Run: bash test_gcp_access.sh

set -e

echo "===== GCP Access Diagnostic ====="
echo ""

# Test 1: Internet connectivity
echo "1. Testing internet connectivity..."
if timeout 5 ping -c 1 8.8.8.8 &>/dev/null; then
    echo "   ✓ Internet works (ping 8.8.8.8 succeeded)"
else
    echo "   ✗ No internet connectivity"
    exit 1
fi

# Test 2: GCP authentication
echo "2. Testing GCP authentication..."
if timeout 10 gcloud auth application-default print-access-token &>/dev/null; then
    TOKEN=$(timeout 10 gcloud auth application-default print-access-token)
    TOKEN_SHORT=$(echo "$TOKEN" | cut -c1-20)
    echo "   ✓ GCP auth valid (token: $TOKEN_SHORT...)"
else
    echo "   ✗ GCP authentication failed or timed out"
    exit 1
fi

# Test 3: GCP project config
echo "3. Testing GCP project configuration..."
PROJECT=$(gcloud config get-value project 2>/dev/null)
if [ "$PROJECT" = "vidgen-504817" ]; then
    echo "   ✓ Project configured: $PROJECT"
else
    echo "   ✗ Project not configured correctly (found: $PROJECT)"
    exit 1
fi

# Test 4: Network proxy
echo "4. Checking for proxy configuration..."
if [ -z "$HTTP_PROXY" ] && [ -z "$HTTPS_PROXY" ]; then
    echo "   ℹ No proxy configured (may be OK if firewall allows GCP)"
else
    echo "   ℹ Proxy configured:"
    [ -n "$HTTP_PROXY" ] && echo "      HTTP_PROXY=$HTTP_PROXY"
    [ -n "$HTTPS_PROXY" ] && echo "      HTTPS_PROXY=$HTTPS_PROXY"
fi

# Test 5: Generic HTTPS connectivity (google.com)
echo "5. Testing generic HTTPS connectivity..."
if timeout 5 curl -I https://www.google.com &>/dev/null; then
    echo "   ✓ HTTPS works (google.com reachable)"
else
    echo "   ✗ HTTPS failed (google.com not reachable)"
    echo "   WARNING: May indicate network/firewall issue"
fi

# Test 6: DNS resolution for GCP
echo "6. Testing DNS for GCP API endpoint..."
if timeout 5 nslookup us-central1-aiplatform.googleapis.com &>/dev/null; then
    echo "   ✓ DNS works (us-central1-aiplatform.googleapis.com resolves)"
else
    echo "   ✗ DNS failed for GCP endpoint"
    echo "   WARNING: Possible DNS/firewall issue"
fi

# Test 7: GCP API endpoint connectivity (THE CRITICAL TEST)
echo "7. Testing GCP Generative AI API endpoint..."
echo "   Attempting: curl to https://us-central1-aiplatform.googleapis.com/"
echo "   (This will timeout if firewall blocks GCP)"
echo ""

if [ -z "$TOKEN" ]; then
    TOKEN=$(timeout 10 gcloud auth application-default print-access-token)
fi

if timeout 10 curl -s --connect-timeout 5 -H "Authorization: Bearer $TOKEN" \
    https://us-central1-aiplatform.googleapis.com/v1/projects/vidgen-504817/locations/us-central1/models \
    &>/dev/null; then
    echo "   ✓ SUCCESS: GCP API endpoint reachable"
    echo "   ✓ Ready to run VidGen production!"
    echo ""
    echo "===== ALL TESTS PASSED ====="
    exit 0
else
    echo "   ✗ TIMEOUT: GCP API endpoint not reachable"
    echo ""
    echo "===== DIAGNOSIS ====="
    echo "Network cannot reach GCP Generative AI APIs."
    echo ""
    echo "Most likely cause:"
    echo "  - Firewall is blocking outbound to *.aiplatform.googleapis.com"
    echo "  - Proxy is required but not configured"
    echo "  - VPN is required but not connected"
    echo ""
    echo "Next steps:"
    echo "  1. Ask IT: 'Is GCP API access allowed from this network?'"
    echo "  2. If no: Request allowlist for *.aiplatform.googleapis.com port 443"
    echo "  3. If proxy required: Set HTTP_PROXY and HTTPS_PROXY env vars"
    echo "  4. If VPN required: Connect to VPN and retry"
    echo "  5. Test from home/mobile network to confirm"
    echo ""
    exit 1
fi

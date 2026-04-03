#!/bin/bash
# =============================================================================
# run_pipeline.sh — Full Closed-Loop Network Automation Pipeline
# =============================================================================
# Automates the complete network lifecycle:
#   1. Apply intent   — generate vendor configs from network_intent.yml
#   2. Deploy         — destroy and redeploy the lab
#   3. Test           — run the full pytest test suite
#   4. Drift check    — confirm live state matches intent
#   5. Report         — generate HTML test report
#
# Usage:
#   bash scripts/run_pipeline.sh                 # full pipeline
#   bash scripts/run_pipeline.sh --skip-deploy   # skip redeploy (lab already up)
#   bash scripts/run_pipeline.sh --node r2       # intent + drift check for one node
# =============================================================================

set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REPORTS_DIR="$PROJECT_ROOT/reports"
TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
REPORT_FILE="$REPORTS_DIR/pipeline_${TIMESTAMP}.html"

SKIP_DEPLOY=false
NODE_FILTER=""

# Parse arguments
for arg in "$@"; do
    case $arg in
        --skip-deploy) SKIP_DEPLOY=true ;;
        --node=*)      NODE_FILTER="${arg#*=}" ;;
    esac
done

mkdir -p "$REPORTS_DIR"

# Colour helpers
GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m'

PIPELINE_START=$(date +%s)
STEPS_PASSED=0
STEPS_FAILED=0

step() {
    echo ""
    echo -e "${CYAN}╔══════════════════════════════════════════════╗${NC}"
    echo -e "${CYAN}║  $1${NC}"
    echo -e "${CYAN}╚══════════════════════════════════════════════╝${NC}"
}

pass() { echo -e "${GREEN}  ✔  $1${NC}"; STEPS_PASSED=$((STEPS_PASSED + 1)); }
fail() { echo -e "${RED}  ✘  $1${NC}"; STEPS_FAILED=$((STEPS_FAILED + 1)); }
info() { echo -e "${YELLOW}  ➜  $1${NC}"; }

cd "$PROJECT_ROOT"

echo ""
echo -e "${CYAN}╔══════════════════════════════════════════════════════════╗${NC}"
echo -e "${CYAN}║   Network Automation Pipeline — $(date '+%Y-%m-%d %H:%M:%S')       ║${NC}"
echo -e "${CYAN}╚══════════════════════════════════════════════════════════╝${NC}"

# =============================================================================
# Step 1 — Apply Intent
# =============================================================================
step "Step 1/4 — Applying network intent"

INTENT_ARGS=""
[ -n "$NODE_FILTER" ] && INTENT_ARGS="--node $NODE_FILTER"

if python3 scripts/apply_intent.py $INTENT_ARGS; then
    pass "Intent applied to host_vars"
else
    fail "apply_intent.py failed"
    exit 1
fi

# =============================================================================
# Step 2 — Deploy
# =============================================================================
if [ "$SKIP_DEPLOY" = true ]; then
    step "Step 2/4 — Deploy (SKIPPED — lab already running)"
    info "Using existing lab. Run without --skip-deploy to redeploy."
else
    step "Step 2/4 — Deploying lab"
    if bash scripts/redeploy.sh; then
        pass "Lab deployed successfully"
    else
        fail "redeploy.sh failed"
        exit 1
    fi
fi

# =============================================================================
# Step 3 — Run Test Suite
# =============================================================================
step "Step 3/4 — Running test suite"
info "Report will be saved to: $REPORT_FILE"

TEST_EXIT=0
if python3 -m pytest tests/test_control_plane.py tests/test_data_plane.py \
    -v \
    --html="$REPORT_FILE" \
    --self-contained-html \
    --tb=short \
    2>&1; then
    pass "All tests passed"
else
    TEST_EXIT=$?
    fail "Some tests failed (see report: $REPORT_FILE)"
fi

# =============================================================================
# Step 4 — Drift Detection
# =============================================================================
step "Step 4/4 — Checking configuration drift"

DRIFT_ARGS=""
[ -n "$NODE_FILTER" ] && DRIFT_ARGS="--node $NODE_FILTER"

DRIFT_EXIT=0
if python3 scripts/diff_config.py $DRIFT_ARGS; then
    pass "Live state matches intent — no drift"
else
    DRIFT_EXIT=$?
    fail "Drift detected — live state does not match intent"
fi

# =============================================================================
# Summary
# =============================================================================
PIPELINE_END=$(date +%s)
DURATION=$((PIPELINE_END - PIPELINE_START))

echo ""
echo -e "${CYAN}╔══════════════════════════════════════════════════════════╗${NC}"
echo -e "${CYAN}║   Pipeline Summary                                       ║${NC}"
echo -e "${CYAN}╚══════════════════════════════════════════════════════════╝${NC}"
echo ""
echo -e "  Duration  : ${DURATION}s"
echo -e "  Report    : $REPORT_FILE"
echo ""

if [ $TEST_EXIT -eq 0 ] && [ $DRIFT_EXIT -eq 0 ]; then
    echo -e "${GREEN}  ╔══════════════════════════════════╗${NC}"
    echo -e "${GREEN}  ║   PIPELINE PASSED ✔              ║${NC}"
    echo -e "${GREEN}  ╚══════════════════════════════════╝${NC}"
    echo ""
    exit 0
else
    echo -e "${RED}  ╔══════════════════════════════════╗${NC}"
    echo -e "${RED}  ║   PIPELINE FAILED ✘              ║${NC}"
    echo -e "${RED}  ╚══════════════════════════════════╝${NC}"
    echo ""
    exit 1
fi

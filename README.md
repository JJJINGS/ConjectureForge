# ConjectureForge (`cforge`)

> **Frugal Open-Conjecture & Lean 4 Formal Proof Framework**
> *Attack open mathematical problems (such as Prof. Zhi-Wei Sun's conjectures in number theory & combinatorics) with minimal quota burn, zero-cheat `#print axioms` auditing, and unified API Key + Official Subscription Account Login.*

---

## Key Capabilities

1. **Dual Auth Architecture (API Keys + Official Subscription Logins)**:
   - **Official Account Logins (Subscription Quota — Zero API Key Needed)**:
     - **Google Gemini Pro / Ultra**: via official Google Gemini CLI (`gemini-login` -> `gemini -p --output-format json` + `.gemini/settings.json` MCP).
     - **OpenAI ChatGPT Plus / Pro**: via official OpenAI Codex CLI (`chatgpt-login` -> `codex exec --ephemeral` + `.codex/config.toml` MCP).
     - **Anthropic Claude Pro / Max**: via official Claude Code CLI (`claude-login` -> `claude -p --output-format json` + `.mcp.json` MCP).
   - **Direct API Keys (BYOK — US Big 3 + Chinese Models + Local Open-Weight Provers)**:
     - **US Big 3**: `gemini` (`GEMINI_API_KEY`), `openai` (`OPENAI_API_KEY`), `anthropic` (`ANTHROPIC_API_KEY`).
     - **Chinese Models (国模原生预设)**: `deepseek` (`DEEPSEEK_API_KEY`), `qwen` (`DASHSCOPE_API_KEY`), `kimi` (`MOONSHOT_API_KEY`), `zhipu` (`ZHIPU_API_KEY`), `siliconflow` (`SILICONFLOW_API_KEY`), `doubao` (`ARK_API_KEY`).
     - **Self-Hosted Open-Weight Provers**: `custom` (`CUSTOM_API_BASE` for vLLM / Ollama / `Goedel-Prover-V2` / `DeepSeek-Prover-V2`).

2. **5-Stage Frugal Open-Conjecture Engine (Built to Protect Subscription RPD & Token Budgets)**:
   - **Stage 1 (Formalize & Spec Check)**: Fuses Lean 4 formalization + SymPy CAS probe generation into **1 single request** on custom problems.
   - **Stage 2 (CAS Counterexample Hunter & Clue Miner)**: Tests thousands of cases in milliseconds via Python + SymPy before touching Lean proof quota. If a counterexample is discovered, automatically switches to synthesizing a **Lean 4 Kernel Disproof (`¬ ∀ n, ...`)**!
   - **Stage 3 (Strategic Lemma DAG Sketch)**: Uses the `deep` model (e.g., `gemini-2.5-pro`) strictly for high-level mathematical decomposition.
   - **Stage 4 (Tiered L0 / L1 / L2 Prover)**:
     - **L0 (`$0`, `0 requests`)**: `ZeroCostTacticEngine` sweeps all `sorry` holes locally using `rfl`, `decide`, `omega`, `forge_ring` (built-in polynomial & determinant normalizer), and `simp`.
     - **L1 (Low-cost worker)**: Goal-sliced compiler error repair routed to `fast` tier (`gemini-2.5-flash` or `deepseek-chat` / `qwen-plus` / `glm-4-flash`).
     - **L2 (Escalation)**: Escalates back to `deep` tier only when L1 stalls, under strict `--max-requests` and `--max-cost` circuit breakers.
   - **Stage 5 (`#print axioms` Kernel Audit & Bounded Horizon Certificates)**:
     - Rejects any hidden `sorryAx`, custom `axiom`, `unsafe`, or vacuous statement.
     - On genuinely unsolved open conjectures (e.g., Zhi-Wei Sun's `arXiv:1211.1588`), locks in proved structural lemmas AND compiles a **100% kernel-verified Bounded Horizon Certificate Theorem (`1 ≤ n ≤ B`)** alongside a Markdown/LaTeX research report.

---

## Quick Start

```bash
git clone https://github.com/JJJINGS/ConjectureForge.git
cd ConjectureForge
chmod +x cforge

# Option 1: Launch the Multi-User Zero-Trust Project Web Studio!
./cforge web --host 0.0.0.0 --port 7860
# Open http://127.0.0.1:7860 (or bind behind Nginx/Caddy HTTPS for public multi-user login):
# - Public multi-user accounts (PBKDF2-SHA256 310k + AES-256-GCM password-derived personal key vault)
# - Ephemeral private guest sandboxes (auto-wiped on sign-out) & 1-click OpenRouter Web OAuth PKCE
# - 4 instant color themes (Ivory Paper / Obsidian / Cambridge / Nordic) & 1-click 中文 / EN toggle
# - Cost ($), Wall-Clock Time (s), Request caps + live SSE stream -> Report (.md) & Lean 4 (.lean) download

# Option 2: Check CLI health & browse Zhi-Wei Sun conjecture benchmarks
./cforge doctor
./cforge list
```

### Scenario A: Using Your Gemini Pro Account Login (Recommended)

```bash
# 1. Install official Google Gemini CLI (if not yet installed) & sign in via Google OAuth
npm install -g @google/gemini-cli
./cforge auth login gemini

# Option A1: Automated 5-stage frugal pipeline (uses Pro for planning, Flash for L1 repairs, hard-capped at 8 requests!)
./cforge solve sun_1211_1588_conj1 --provider gemini-login --max-requests 8
./cforge solve "对任意奇素数 p > 3，证明 p^2 - 1 能被 24 整除" --provider gemini-login

# Option A2: Interactive session inside official Gemini CLI with ConjectureForge MCP tools auto-mounted!
./cforge integrate
gemini
```

*(Same workflow applies to ChatGPT via `./cforge auth login chatgpt` and Claude Code via `./cforge auth login claude`!)*

### Scenario B: Hybrid Routing (Gemini Pro Login + Frugal Chinese Model API)

Offload all routine L1 tactic repairs to DeepSeek / Qwen / Zhipu while keeping Gemini Pro exclusively for deep mathematical planning:

```bash
./cforge auth set-key deepseek sk-xxxx --as-fast
./cforge auth route --deep gemini-login:gemini-2.5-pro --fast deepseek:deepseek-chat --max-requests 10
./cforge solve sun_135_conjecture
```

### Scenario C: Pure BYOK API Keys (US Big 3 or Chinese Models)

```bash
export GEMINI_API_KEY="AIza..."
# or DEEPSEEK_API_KEY / DASHSCOPE_API_KEY / MOONSHOT_API_KEY / ZHIPU_API_KEY / OPENAI_API_KEY / ANTHROPIC_API_KEY
./cforge auth status
./cforge solve sun_det_quadratic_3x3
./cforge solve sun_1211_1588_sqrt_variant
./cforge ledger
```

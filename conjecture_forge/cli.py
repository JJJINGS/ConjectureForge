"""Command-Line Interface (`cforge`) for ConjectureForge."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Optional

import click
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from conjecture_forge import __version__
from conjecture_forge.benchmarks.zw_sun import get_benchmark, list_benchmarks
from conjecture_forge.cas.explorer import CASExplorer
from conjecture_forge.config import BudgetPolicy, ForgeConfig
from conjecture_forge.core.pipeline import ConjecturePipeline
from conjecture_forge.core.store import ProofStore
from conjecture_forge.integrations import write_official_cli_integrations
from conjecture_forge.lean.auditor import SpecAuditor
from conjecture_forge.lean.verifier import LeanVerifier
from conjecture_forge.lean.workspace import LeanWorkspace
from conjecture_forge.lean.zero_cost import ZeroCostTacticEngine
from conjecture_forge.mcp_server import ConjectureForgeMCPServer
from conjecture_forge.web.server import run_web_server
from conjecture_forge.providers.registry import (
    PROVIDERS,
    check_cli_auth_hint,
    find_cli_binary,
    resolve_api_key,
    resolve_base_url,
    resolve_provider_name,
)
from conjecture_forge.providers.router import FrugalModelRouter


console = Console()
PROJECT_ROOT = Path(__file__).resolve().parents[1]


@click.group()
@click.version_option(__version__, prog_name="ConjectureForge (cforge)")
def main() -> None:
    """ConjectureForge: Frugal Open-Conjecture & Lean 4 Formal Proof Framework."""


@main.command("doctor")
def cmd_doctor() -> None:
    """Check Lean 4 kernel, SymPy CAS sandbox, API keys, and Gemini/ChatGPT/Claude logins."""
    cfg = ForgeConfig.load(PROJECT_ROOT)
    ws = LeanWorkspace(PROJECT_ROOT / "lean_workspace")

    table = Table(title="ConjectureForge System Health (`cforge doctor`)")
    table.add_column("Component", style="cyan", no_wrap=True)
    table.add_column("Status", style="bold")
    table.add_column("Details")

    table.add_row("Python Runtime", "[green]OK[/green]", sys.version.split()[0])
    try:
        import sympy

        table.add_row("SymPy CAS Engine", "[green]OK[/green]", f"sympy {sympy.__version__}")
    except ImportError:
        table.add_row("SymPy CAS Engine", "[red]MISSING[/red]", "Install via `pip install sympy`")

    if ws.is_available():
        ok_b, msg_b = ws.ensure_built()
        st = "[green]OK[/green]" if ok_b else "[red]BUILD FAILED[/red]"
        table.add_row("Lean 4 Kernel & Prelude", st, f"{ws.get_version()} ({msg_b})")
    else:
        table.add_row(
            "Lean 4 Kernel & Prelude",
            "[red]MISSING[/red]",
            "Install elan: `curl -sSf https://raw.githubusercontent.com/leanprover/elan/master/elan-init.sh | sh`",
        )

    for pname in ("gemini-login", "chatgpt-login", "claude-login"):
        spec = PROVIDERS[pname]
        ok_cli, hint = check_cli_auth_hint(spec, cfg)
        st = "[green]READY[/green]" if ok_cli else "[yellow]NOT INSTALLED[/yellow]"
        table.add_row(f"Account Login ({pname})", st, hint)

    configured_keys = [
        p for p, spec in PROVIDERS.items() if spec.auth_mode == "api_key" and resolve_api_key(spec, cfg)
    ]
    key_detail = ", ".join(configured_keys) if configured_keys else "None set yet (use `cforge auth set-key` or env vars)"
    table.add_row("Direct API Keys (BYOK)", "[green]OK[/green]" if configured_keys else "[yellow]NONE[/yellow]", key_detail)

    router = FrugalModelRouter(cfg)
    d_spec, d_mod = router.resolve_tier("deep")
    f_spec, f_mod = router.resolve_tier("fast")
    table.add_row(
        "Active Frugal Routing",
        "[cyan]ACTIVE[/cyan]",
        f"Deep(L2) -> {d_spec.name}:{d_mod or 'default'} | Fast(L1) -> {f_spec.name}:{f_mod or 'default'} "
        f"(cap: {cfg.budget.max_requests} reqs / ${cfg.budget.max_cost_usd:.2f})",
    )

    console.print(table)


@main.group("auth")
def auth_group() -> None:
    """Manage Official Account Logins (Gemini/ChatGPT/Claude) & Direct API Keys (US/CN)."""


@auth_group.command("status")
def auth_status() -> None:
    """List all supported account-login CLIs and US/Chinese API key providers."""
    cfg = ForgeConfig.load(PROJECT_ROOT)
    table = Table(title="Supported Providers (Official Subscription Logins + US Big 3 + Chinese Models)")
    table.add_column("Provider ID", style="cyan", no_wrap=True)
    table.add_column("Region/Type", no_wrap=True)
    table.add_column("Status", style="bold")
    table.add_column("Default Deep / Fast Models")
    table.add_column("How to Connect / Notes")

    for name, spec in PROVIDERS.items():
        if spec.auth_mode == "cli_login":
            ok, hint = check_cli_auth_hint(spec, cfg)
            status = "[green]CLI FOUND[/green]" if ok else "[dim]CLI NOT FOUND[/dim]"
            note = hint
        elif spec.auth_mode == "api_key":
            key = resolve_api_key(spec, cfg)
            masked = f"{key[:4]}...{key[-3:]}" if key and len(key) > 8 else ("SET" if key else "")
            status = f"[green]KEY ({masked})[/green]" if key else "[dim]NO KEY[/dim]"
            env_str = "/".join(spec.env_vars)
            note = f"Env: `{env_str}` | Base: `{resolve_base_url(spec, cfg)}`"
        else:
            status = "[green]BUILT-IN[/green]"
            note = spec.notes

        models_str = f"{spec.default_deep_model or '(CLI default)'} / {spec.default_fast_model or '(CLI default)'}"
        table.add_row(name, f"{spec.region} · {spec.auth_mode}", status, models_str, note)

    console.print(table)
    router = FrugalModelRouter(cfg)
    ds, dm = router.resolve_tier("deep")
    fs, fm = router.resolve_tier("fast")
    console.print(
        Panel(
            f"[bold]Deep Planner (L2):[/bold] `{ds.name}` (`{dm or 'default'}`)\n"
            f"[bold]Fast Worker  (L1):[/bold] `{fs.name}` (`{fm or 'default'}`)\n"
            f"[bold]Per-Problem Quota Guard:[/bold] max_requests={cfg.budget.max_requests}, "
            f"max_tokens={cfg.budget.max_tokens}, max_cost=${cfg.budget.max_cost_usd:.2f}",
            title="Current Frugal Routing & Quota Policy",
            border_style="green",
        )
    )


@auth_group.command("login")
@click.argument("service", type=click.Choice(["gemini", "chatgpt", "claude"], case_sensitive=False))
@click.option("--set-default/--no-set-default", default=True, help="Set this account login as the default provider.")
def auth_login(service: str, set_default: bool) -> None:
    """Sign in with your Gemini Pro, ChatGPT Plus/Pro, or Claude Code account via official CLI."""
    cfg = ForgeConfig.load(PROJECT_ROOT)
    mapping = {
        "gemini": "gemini-login",
        "chatgpt": "chatgpt-login",
        "claude": "claude-login",
    }
    pname = mapping[service.lower()]
    spec = PROVIDERS[pname]

    # Always write MCP & skill integration files so interactive CLI mode works immediately too!
    written = write_official_cli_integrations(PROJECT_ROOT)
    binary = find_cli_binary(spec, cfg)

    if set_default:
        cfg.deep_provider = pname
        cfg.deep_model = spec.default_deep_model
        # Keep Chinese fast API if user explicitly set one; otherwise use fast model on same subscription
        if cfg.fast_provider in ("auto", pname):
            cfg.fast_provider = pname
            cfg.fast_model = spec.default_fast_model
        cfg.save()

    if not binary:
        console.print(
            Panel(
                f"1. Install the official CLI:\n"
                f"   [bold cyan]{spec.cli_install_cmd}[/bold cyan]\n\n"
                f"2. Run the official account sign-in once:\n"
                f"   [bold cyan]{spec.cli_login_cmd}[/bold cyan]\n\n"
                f"3. Then run ConjectureForge in either mode:\n"
                f"   • Automated 5-stage pipeline: [bold green]./cforge solve sun_1211_1588_conj1 --provider {pname}[/bold green]\n"
                f"   • Interactive MCP session:    [bold green]{spec.cli_binary}[/bold green] (MCP config already generated in `{PROJECT_ROOT}`!)",
                title=f"Official {spec.display_name} Setup",
                border_style="yellow",
            )
        )
        return

    console.print(f"[cyan]Launching official `{spec.cli_login_cmd}` using `{binary}`...[/cyan]")
    login_parts = spec.cli_login_cmd.split()
    login_parts[0] = binary
    subprocess.run(login_parts, check=False)
    console.print(
        f"[green]Account login flow finished! Default provider set to `{pname}` (MCP integrations written: {len(written)} files).[/green]"
    )


@auth_group.command("set-key")
@click.argument("provider")
@click.argument("api_key")
@click.option("--base-url", default="", help="Optional custom OpenAI-compatible base URL.")
@click.option("--as-fast", is_flag=True, help="Set this provider as the L1 `fast` worker (great for Chinese frugal APIs).")
@click.option("--as-deep", is_flag=True, help="Set this provider as the L2 `deep` planner.")
def auth_set_key(provider: str, api_key: str, base_url: str, as_fast: bool, as_deep: bool) -> None:
    """Save an API key for US Big 3 (`gemini`, `openai`, `anthropic`) or Chinese models (`deepseek`, `qwen`, `kimi`, `zhipu`, `siliconflow`, `doubao`, `custom`)."""
    pname = resolve_provider_name(provider)
    if pname not in PROVIDERS or PROVIDERS[pname].auth_mode != "api_key":
        valid = [k for k, v in PROVIDERS.items() if v.auth_mode == "api_key"]
        raise click.ClickException(f"Provider `{provider}` is not an API-key provider. Valid options: {', '.join(valid)}")

    cfg = ForgeConfig.load(PROJECT_ROOT)
    cfg.api_keys[pname] = api_key.strip()
    if base_url.strip():
        cfg.base_urls[pname] = base_url.strip()
    if as_deep:
        cfg.deep_provider = pname
        cfg.deep_model = PROVIDERS[pname].default_deep_model
    if as_fast:
        cfg.fast_provider = pname
        cfg.fast_model = PROVIDERS[pname].default_fast_model
    saved_to = cfg.save()
    console.print(f"[green]Saved API key for `{pname}` to `{saved_to}` (chmod 600).[/green]")


@auth_group.command("route")
@click.option("--deep", default="", help="Deep planner `provider` or `provider:model` (e.g. `gemini-login:gemini-2.5-pro`).")
@click.option("--fast", default="", help="Fast worker `provider` or `provider:model` (e.g. `deepseek:deepseek-chat`).")
@click.option("--max-requests", type=int, default=None, help="Max LLM requests per problem (protects daily quota).")
@click.option("--max-cost", type=float, default=None, help="Max API USD spend per problem.")
def auth_route(deep: str, fast: str, max_requests: Optional[int], max_cost: Optional[float]) -> None:
    """Configure hybrid two-tier routing (e.g. Gemini Pro login for L2 + DeepSeek/Flash for L1) and quota caps."""
    cfg = ForgeConfig.load(PROJECT_ROOT)
    if deep:
        p, _, m = deep.partition(":")
        pname = resolve_provider_name(p)
        if pname != "auto" and pname not in PROVIDERS:
            raise click.ClickException(f"Unknown provider `{p}`")
        cfg.deep_provider = pname
        cfg.deep_model = m
    if fast:
        p, _, m = fast.partition(":")
        pname = resolve_provider_name(p)
        if pname != "auto" and pname not in PROVIDERS:
            raise click.ClickException(f"Unknown provider `{p}`")
        cfg.fast_provider = pname
        cfg.fast_model = m
    if max_requests is not None:
        cfg.budget.max_requests = max_requests
    if max_cost is not None:
        cfg.budget.max_cost_usd = max_cost
    cfg.save()
    console.print("[green]Updated frugal routing & quota policy![/green]")


@main.command("list")
def cmd_list() -> None:
    """List curated Zhi-Wei Sun conjectures, theorems, and counterexample benchmarks."""
    table = Table(title="Zhi-Wei Sun Conjecture & Formal Proof Benchmark Suite")
    table.add_column("ID", style="cyan", no_wrap=True)
    table.add_column("Status", no_wrap=True)
    table.add_column("Title")
    table.add_column("Citation")

    badge = {
        "proved_theorem": "[green]Proved Theorem[/green]",
        "counterexample_variant": "[yellow]Counterexample Test[/yellow]",
        "open_conjecture": "[magenta]OPEN Conjecture[/magenta]",
    }
    for b in list_benchmarks():
        table.add_row(b.id, badge.get(b.literature_status, b.literature_status), b.title, b.citation)
    console.print(table)


@main.command("explore")
@click.argument("target")
def cmd_explore(target: str) -> None:
    """Run Stage 2 SymPy CAS counterexample hunter & clue discovery standalone (0 LLM quota!)."""
    cfg = ForgeConfig.load(PROJECT_ROOT)
    cas = CASExplorer(timeout_sec=cfg.cas_timeout_sec)
    bench = get_benchmark(target)
    if bench:
        script = bench.cas_script
        title = bench.title
    elif Path(target).exists():
        script = Path(target).read_text(encoding="utf-8")
        title = target
    else:
        raise click.ClickException("Pass a benchmark ID (from `cforge list`) or path to a Python CAS probe script.")

    rep = cas.run_script(script)
    console.print(
        Panel(
            f"[bold]Status:[/bold] `{rep.status}` ({rep.elapsed_ms} ms)\n"
            f"[bold]Summary:[/bold] {rep.summary}\n"
            f"[bold]Range Checked:[/bold] {rep.bound_tested} ({rep.checked_count} cases)\n"
            f"[bold]Counterexample:[/bold] {json.dumps(rep.counterexample, ensure_ascii=False) if rep.counterexample else 'None'}\n\n"
            + "\n".join(f"• {c}" for c in rep.clues),
            title=f"Stage 2 CAS Report — {title}",
            border_style="yellow" if rep.counterexample else "cyan",
        )
    )


@main.command("verify")
@click.argument("lean_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--auto-fill/--no-auto-fill", default=True, help="Sweep open `sorry` holes with L0 zero-cost tactics first.")
@click.option("--write-back", is_flag=True, help="Write L0-filled tactics back into the file if holes are closed.")
def cmd_verify(lean_file: Path, auto_fill: bool, write_back: bool) -> None:
    """Verify a Lean 4 file in the kernel, auto-close L0 `sorry` holes, and run `#print axioms` audit."""
    cfg = ForgeConfig.load(PROJECT_ROOT)
    ws = LeanWorkspace(PROJECT_ROOT / "lean_workspace")
    verifier = LeanVerifier(ws, timeout_sec=cfg.lean_timeout_sec)
    zero_cost = ZeroCostTacticEngine(verifier)
    auditor = SpecAuditor(verifier)

    code = lean_file.read_text(encoding="utf-8")
    if auto_fill:
        sw = zero_cost.sweep(code)
        if sw.holes_closed > 0:
            console.print(
                f"[green]L0 Zero-Cost Engine closed {sw.holes_closed}/{sw.holes_found} `sorry` holes via {sw.closed_tactics}![/green]"
            )
            code = sw.updated_code
            if write_back:
                lean_file.write_text(code, encoding="utf-8")

    ver = verifier.verify_code(code, check_axioms=True, tag="cli_verify")
    aud = auditor.static_audit(code, ver, require_no_sorry=True)

    style = "green" if (ver.fully_proved and aud.passed) else "red"
    ax_str = "\n".join(
        f"  • `{t}`: {axs or 'zero axioms (pure kernel)'}" for t, axs in ver.axioms_by_theorem.items()
    ) or "  • (none)"
    body = (
        f"[bold]Fully Proved & Audited:[/bold] `{ver.fully_proved and aud.passed}` ({ver.elapsed_ms} ms)\n"
        f"[bold]Theorems:[/bold] {', '.join(ver.theorem_names) or 'none'}\n"
        f"[bold]Kernel Axioms (`#print axioms`):[/bold]\n{ax_str}"
    )
    if not ver.ok:
        body += f"\n\n[bold red]Compiler Diagnostics:[/bold red]\n{ver.format_diagnostics_for_llm(code)}"
    if aud.issues:
        body += "\n\n[bold yellow]Audit Issues:[/bold yellow]\n" + "\n".join(f"  - {i}" for i in aud.issues)
    console.print(Panel(body, title=f"Lean 4 Kernel Verification — {lean_file.name}", border_style=style))
    if not (ver.fully_proved and aud.passed):
        sys.exit(1)


@main.command("solve")
@click.argument("target")
@click.option("--provider", default=None, help="Override provider (e.g. `gemini-login`, `deepseek`, `gemini`, `claude-login`, `chatgpt-login`, `offline`).")
@click.option("--max-requests", type=int, default=None, help="Hard cap on LLM requests for this run.")
@click.option("--max-cost", type=float, default=None, help="Hard cap on USD spend for this run.")
@click.option("--max-time", type=int, default=None, help="Hard cap on wall-clock seconds for this run.")
@click.option("--json-out", is_flag=True, help="Print full machine-readable JSON outcome.")
def cmd_solve(
    target: str,
    provider: Optional[str],
    max_requests: Optional[int],
    max_cost: Optional[float],
    max_time: Optional[int],
    json_out: bool,
) -> None:
    """Attack a Zhi-Wei Sun benchmark ID or open conjecture through the frugal 5-stage pipeline."""
    cfg = ForgeConfig.load(PROJECT_ROOT)
    budget = BudgetPolicy(
        max_requests=max_requests if max_requests is not None else cfg.budget.max_requests,
        max_tokens=cfg.budget.max_tokens,
        max_cost_usd=max_cost if max_cost is not None else cfg.budget.max_cost_usd,
        max_time_sec=max_time if max_time is not None else cfg.budget.max_time_sec,
        enable_prompt_cache=cfg.budget.enable_prompt_cache,
        enable_response_cache=cfg.budget.enable_response_cache,
        fuse_stage1_and_cas=cfg.budget.fuse_stage1_and_cas,
    )

    def _on_stage(stage: str, msg: str) -> None:
        if not json_out:
            console.print(f"[bold cyan][{stage}][/bold cyan] {msg}")

    pipe = ConjecturePipeline(
        cfg=cfg,
        workspace_root=PROJECT_ROOT,
        override_provider=provider,
        override_budget=budget,
        on_event=_on_stage,
    )
    outcome = pipe.solve(target)

    if json_out:
        click.echo(json.dumps(outcome.to_dict(), indent=2, ensure_ascii=False))
        return

    color_map = {
        "PROVED_BY_LEAN_KERNEL": "green",
        "DISPROVED_BY_LEAN_KERNEL": "yellow",
        "PARTIAL_PROGRESS_WITH_BOUNDED_CERTIFICATE": "cyan",
        "EXPLORED_NEEDS_LLM_FOR_PROOF": "magenta",
    }
    led = outcome.ledger
    ver = outcome.verification
    ax_summary = ", ".join(
        f"{k}: {v or '0 axioms'}" for k, v in (ver.get("axioms_by_theorem") or {}).items()
    )
    console.print(
        Panel(
            f"[bold]Title:[/bold] {outcome.title}\n"
            f"[bold]Verdict:[/bold] [{color_map.get(outcome.verdict, 'white')}]{outcome.verdict}[/]\n"
            f"[bold]Kernel Axioms:[/bold] {ax_summary or 'N/A'}\n"
            f"[bold]Quota Consumed:[/bold] {led['requests_used']} requests | "
            f"{led['zero_cost_holes_closed']} L0 zero-cost holes closed | "
            f"{led['prompt_tokens'] + led['completion_tokens']} tokens | "
            f"${led['cost_usd']:.5f}\n"
            f"[bold]Verified Lean File:[/bold] `{outcome.lean_artifact_path}`\n"
            f"[bold]Research Report:[/bold]    `{outcome.report_path}`",
            title=f"ConjectureForge Outcome ({outcome.run_id})",
            border_style=color_map.get(outcome.verdict, "white"),
        )
    )


@main.command("ledger")
def cmd_ledger() -> None:
    """View cumulative request quota, zero-cost holes closed, token cache hits, and spend."""
    store = ProofStore()
    summary = store.get_global_ledger_summary()
    t = summary["totals"]
    console.print(
        Panel(
            f"[bold]Total Runs:[/bold] {t.get('total_runs', 0)}\n"
            f"[bold]Total LLM Requests:[/bold] {t.get('total_requests', 0)} "
            f"(Cache Hits Saved: {t.get('total_cache_hits', 0)})\n"
            f"[bold]L0 Zero-Cost `sorry` Holes Closed:[/bold] [green]{t.get('total_zero_cost_closed', 0)}[/green] (0 tokens!)\n"
            f"[bold]Total Tokens:[/bold] {t.get('total_tokens', 0)} "
            f"(Prefix-Cached: {t.get('total_cached_tokens', 0)})\n"
            f"[bold]Total API Cost (USD):[/bold] ${float(t.get('total_cost_usd', 0.0)):.5f}",
            title="ConjectureForge Frugal Quota & Cost Ledger",
            border_style="cyan",
        )
    )
    if summary["recent_runs"]:
        rt = Table(title="Recent Conjecture Runs")
        rt.add_column("Run ID", style="dim")
        rt.add_column("Conjecture", style="cyan")
        rt.add_column("Verdict")
        rt.add_column("Reqs", justify="right")
        rt.add_column("L0 Closed", justify="right")
        rt.add_column("Tokens", justify="right")
        rt.add_column("USD", justify="right")
        for r in summary["recent_runs"]:
            rt.add_row(
                r["run_id"],
                r["conjecture_id"],
                r["verdict"],
                str(r["requests_used"]),
                str(r["zero_cost_closed"]),
                str(r["total_tokens"]),
                f"${float(r['cost_usd']):.4f}",
            )
        console.print(rt)


@main.command("integrate")
def cmd_integrate() -> None:
    """Generate MCP & Playbook configs for Gemini CLI, Claude Code, and OpenAI Codex CLI."""
    written = write_official_cli_integrations(PROJECT_ROOT)
    lines = "\n".join(f"  • `{p}`" for p in written)
    console.print(
        Panel(
            f"Generated official MCP & research playbook configurations:\n{lines}\n\n"
            "[bold]How to use with your Gemini Pro subscription right now:[/bold]\n"
            "  1. `cd " + str(PROJECT_ROOT) + "`\n"
            "  2. Run `gemini` (log in with Google AI Pro if prompted)\n"
            "  3. Either drive interactively inside `gemini` (MCP tools auto-loaded!) OR run:\n"
            "     `./cforge solve sun_1211_1588_conj1 --provider gemini-login`",
            title="Official CLI Integrations Ready",
            border_style="green",
        )
    )


@main.command("mcp")
def cmd_mcp() -> None:
    """Run the ConjectureForge Model Context Protocol (MCP) stdio server."""
    server = ConjectureForgeMCPServer(PROJECT_ROOT)
    server.serve_forever()


@main.command("setup-oauth-clis")
def cmd_setup_oauth_clis() -> None:
    """Install official Google Gemini, OpenAI Codex, and Anthropic Claude Code CLIs for 1-click Web OAuth sign-in."""
    from conjecture_forge.providers.clients import _augmented_path

    env = {"PATH": _augmented_path(), "HOME": str(Path.home())}
    npm_bin = Path.home() / ".local" / "node" / "bin" / "npm"
    npm_cmd = str(npm_bin) if npm_bin.exists() else "npm"
    console.print("[cyan]Installing @google/gemini-cli, @openai/codex, and @anthropic-ai/claude-code...[/cyan]")
    rc = subprocess.run(
        [npm_cmd, "install", "-g", "@google/gemini-cli", "@openai/codex", "@anthropic-ai/claude-code"],
        env=env,
        check=False,
    ).returncode
    if rc == 0:
        console.print("[green]All 3 official OAuth CLIs installed! 1-click Web Sign-In is ready in `./cforge web`.[/green]")
    else:
        raise click.ClickException("npm install failed — ensure Node.js >= 20 is installed first.")


@main.command("web")
@click.option("--host", default="0.0.0.0", show_default=True, help="Bind address (0.0.0.0 allows public/LAN multi-user login).")
@click.option("--port", type=int, default=7860, show_default=True, help="HTTP port for ConjectureForge Web Studio.")
def cmd_web(host: str, port: int) -> None:
    """Launch the Multi-User Zero-Trust ConjectureForge Web Studio."""
    url = f"http://127.0.0.1:{port}" if host in ("0.0.0.0", "127.0.0.1") else f"http://{host}:{port}"
    console.print(
        Panel(
            f"[bold green]ConjectureForge Multi-User Web Studio is live![/bold green]\n\n"
            f"  • Browser URL:   [bold cyan]{url}[/bold cyan] (bound to `{host}:{port}`)\n"
            f"  • Security:      PBKDF2-SHA256 Auth · AES-256-GCM Zero-Knowledge Vault · Strict Per-User Isolation · CAS AST Sandbox\n"
            f"  • UI Controls:   4 Instant Color Themes · 1-Click 中文/EN Switch · Cost & Time Caps · Report + `.lean` Export\n\n"
            f"[dim]Press Ctrl+C to stop the server.[/dim]",
            title="ConjectureForge Web Studio",
            border_style="cyan",
        )
    )
    run_web_server(host=host, port=port, project_dir=PROJECT_ROOT)


if __name__ == "__main__":
    main()

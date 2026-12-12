"""Admin command line. Run `stockscreener --help`."""

import asyncio
from typing import Any

import typer
from sqlalchemy import select, text

from stockscreener import auth
from stockscreener.db.models import User
from stockscreener.db.session import get_sessionmaker

app = typer.Typer(help="StockScreener admin commands.", no_args_is_help=True)


@app.command("create-user")
def create_user(
    email: str = typer.Option(..., prompt=True, help="Login email."),
    name: str = typer.Option(..., prompt="Display name", help="Name shown in the app."),
    admin: bool = typer.Option(False, "--admin", help="Give admin rights."),
    password: str = typer.Option(
        ..., prompt=True, hide_input=True, confirmation_prompt=True, help="Login password."
    ),
) -> None:
    """Create a login account (there is no public sign-up)."""

    async def _run() -> User:
        async with get_sessionmaker()() as db:
            return await auth.create_user(
                db, email=email, display_name=name, password=password, is_admin=admin
            )

    try:
        user = asyncio.run(_run())
    except auth.UserError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from exc
    role = "admin" if user.is_admin else "user"
    typer.secho(f"Created {role} {user.email} (id {user.id}).", fg=typer.colors.GREEN)


@app.command("list-users")
def list_users() -> None:
    """List login accounts."""

    async def _run() -> list[User]:
        async with get_sessionmaker()() as db:
            return list((await db.scalars(select(User).order_by(User.id))).all())

    for u in asyncio.run(_run()):
        flags = ", ".join(
            f for f, on in (("admin", u.is_admin), ("inactive", not u.is_active)) if on
        )
        typer.echo(f"{u.id:>4}  {u.email:<40} {u.display_name}{f'  [{flags}]' if flags else ''}")


@app.command("db-check")
def db_check() -> None:
    """Check the database connection and required extensions."""

    async def _run() -> list[str]:
        async with get_sessionmaker()() as db:
            rows = await db.execute(
                text("SELECT extname FROM pg_extension WHERE extname IN ('timescaledb', 'vector')")
            )
            return sorted(r[0] for r in rows)

    exts = asyncio.run(_run())
    typer.echo(f"Connected. Extensions present: {', '.join(exts) or 'none'}")
    missing = {"timescaledb", "vector"} - set(exts)
    if missing:
        typer.secho(
            f"Missing: {', '.join(sorted(missing))} (run migrations)", fg=typer.colors.YELLOW
        )
        raise typer.Exit(1)


data_app = typer.Typer(help="Run data jobs now (normally scheduled in the worker).")
app.add_typer(data_app, name="data")


def _run_job(name: str, *args: int) -> None:
    import json

    from stockscreener.workers import jobs

    fn = getattr(jobs, name)
    result = asyncio.run(fn({}, *args))
    typer.echo(json.dumps(result, indent=2, default=str))


@data_app.command("bootstrap")
def data_bootstrap() -> None:
    """Load stock lists, FX and price history if the database is empty."""
    _run_job("bootstrap")


@data_app.command("universes")
def data_universes() -> None:
    """Refresh S&P 500, S&P/TSX 60 and S&P/TSX Composite membership."""
    _run_job("sync_universes")


@data_app.command("history")
def data_history() -> None:
    """Rebuild past S&P 500 membership (R7), then look for former members' prices."""
    _run_job("membership_history")


@data_app.command("former-prices")
def data_former_prices() -> None:
    """Look for prices of former S&P 500 members (Yahoo, then Tiingo within its limits)."""
    _run_job("former_prices")


@data_app.command("sector-history")
def data_sector_history() -> None:
    """Rebuild the full history of valuation vs sector peers (R3; weekly job)."""
    _run_job("sector_history")


@data_app.command("prices")
def data_prices() -> None:
    """Fetch new daily prices for tracked securities, then recompute signals."""
    _run_job("daily_prices")


@data_app.command("fx")
def data_fx() -> None:
    """Fetch USD/CAD rates from the Bank of Canada."""
    _run_job("daily_fx")


@data_app.command("sec")
def data_sec() -> None:
    """Fetch new SEC filings (fundamentals, insider trades, earnings releases)."""
    _run_job("sec_daily")


@data_app.command("yahoo-fundamentals")
def data_yahoo_fundamentals() -> None:
    """Refresh earnings dates/surprises and Yahoo statements (TSX-only companies)."""
    _run_job("yahoo_fundamentals")


@data_app.command("snapshots")
def data_snapshots() -> None:
    """Snapshot analyst estimates, recommendations and short interest now."""
    _run_job("analyst_snapshots")


@data_app.command("news")
def data_news() -> None:
    """Fetch news now and refresh news signals."""
    _run_job("news_ingest")


@data_app.command("social")
def data_social() -> None:
    """Fetch Reddit posts now and refresh social signals."""
    _run_job("social_ingest")


@data_app.command("social-credibility")
def data_social_credibility() -> None:
    """Recompute social account and community credibility now."""
    _run_job("social_credibility")


@data_app.command("signals")
def data_signals() -> None:
    """Recompute technical signals for tracked securities."""
    _run_job("signals_all")


@data_app.command("alerts")
def data_alerts() -> None:
    """Raise new alerts, queue due daily briefings and deliver them now."""
    _run_job("evaluate_alerts")


@data_app.command("paper")
def data_paper() -> None:
    """Bring paper trading accounts up to date (fills, stops, model decisions)."""
    _run_job("paper_trading")


@data_app.command("autopilot")
def data_autopilot() -> None:
    """Autopilot now: judge challengers, start the next experiment, queue summaries."""
    _run_job("autopilot_tick")


@data_app.command("scores")
def data_scores() -> None:
    """Store every active model's scores for tracked securities (screener)."""
    _run_job("score_universe_job")


research_app = typer.Typer(help="Research kit: signal scorecard and model comparison.")
app.add_typer(research_app, name="research")


@research_app.command("run")
def research_run(
    user_id: int = typer.Option(..., help="Owner (see list-users)."),
    profile_id: int = typer.Option(..., help="Model to study (id from the Models page)."),
    universe: str = typer.Option("sp500", help="sp500, tsx60, tsxcomp or both."),
    step: int = typer.Option(5, help="Sample every N sessions."),
    ml: bool = typer.Option(True, help="Include gradient-boosted trees."),
    out: str | None = typer.Option(None, help="Also write report.md/summary.json here."),
) -> None:
    """Build the dataset and analyze it now (no queue). Takes a long time on big universes."""
    from stockscreener.db.models import ResearchRun
    from stockscreener.research.config import ResearchSpec
    from stockscreener.research.service import execute
    from stockscreener.scoring import service as scoring

    spec = ResearchSpec.model_validate({"universe": universe, "step": step, "ml": ml})

    async def _run() -> ResearchRun | None:
        async with get_sessionmaker()() as db:
            pw = await scoring.get_profile(db, user_id, profile_id)
            run = ResearchRun(
                user_id=user_id,
                profile_id=profile_id,
                model_version_id=pw.version.id,
                name=f"{pw.profile.name} v{pw.version.version} (command line)",
                spec=spec.model_dump(mode="json"),
                model_config_snapshot=pw.version.config,
                status="queued",
            )
            db.add(run)
            await db.commit()
            await execute(db, run.id)
            return await db.get(ResearchRun, run.id)

    run = asyncio.run(_run())
    if run is None or run.status != "done":
        typer.secho(f"Failed: {run.error if run else 'not found'}", fg=typer.colors.RED, err=True)
        raise typer.Exit(1)
    typer.secho(f"Done: research run {run.id}, dataset {run.dataset_path}", fg=typer.colors.GREEN)
    if out:
        _write_outputs(run.id, out)


def _write_outputs(run_id: int, out: str) -> None:
    import json
    from pathlib import Path

    from stockscreener.db.models import ResearchRun
    from stockscreener.research.report import dumps

    async def _get() -> ResearchRun | None:
        async with get_sessionmaker()() as db:
            return await db.get(ResearchRun, run_id)

    run = asyncio.run(_get())
    if run is None or run.status != "done":
        typer.secho("That run isn't finished.", fg=typer.colors.RED, err=True)
        raise typer.Exit(1)
    d = Path(out)
    d.mkdir(parents=True, exist_ok=True)
    (d / "summary.json").write_text(dumps(run.summary or {}))
    (d / "report.md").write_text(run.report or "")
    (d / "suggested_model.json").write_text(json.dumps(run.suggested_config or {}, indent=1))
    typer.echo(f"Wrote report.md, summary.json and suggested_model.json to {d}")


@research_app.command("export")
def research_export(run_id: int, out: str = typer.Option(".", help="Folder to write to.")) -> None:
    """Write a finished run's report.md, summary.json and suggested_model.json."""
    _write_outputs(run_id, out)


@research_app.command("analyze")
def research_analyze(
    dataset: str = typer.Argument(..., help="A run_<id>.parquet (its .json must be next to it)."),
    out: str = typer.Option("research_out", help="Folder to write to."),
) -> None:
    """Analyze a downloaded dataset on any computer (no database needed)."""
    from pathlib import Path

    from stockscreener.research.analyze import analyze_files

    outcome = analyze_files(Path(dataset), Path(out))
    typer.echo(f"Wrote report.md, summary.json and suggested_model.json to {out}")
    typer.echo(f"{len(outcome.changes)} suggested weight changes.")


optimize_app = typer.Typer(help="Optimizer: search weightings and trading rules, with checks.")
app.add_typer(optimize_app, name="optimize")


@optimize_app.command("run")
def optimize_run(
    user_id: int = typer.Option(..., help="Owner (see list-users)."),
    profile_id: int = typer.Option(..., help="Model to tune (id from the Models page)."),
    universe: str = typer.Option("sp500", help="sp500, tsx60 or tsxcomp."),
    size: str = typer.Option("full", help="quick or full."),
    research_run: int | None = typer.Option(None, help="Also try this research run's weights."),
    deep: bool = typer.Option(False, help="Also search thousands of weightings (R10a)."),
    deep_indicators: bool = typer.Option(
        False, help="Deep search over indicator settings too (R10b; implies --deep)."
    ),
    out: str | None = typer.Option(None, help="Also write report.md/summary.json here."),
) -> None:
    """Run the optimizer now (no queue). Takes hours on the S&P 500."""
    from stockscreener.db.models import OptimizerRun
    from stockscreener.optimize.config import OptimizerSpec
    from stockscreener.optimize.service import execute
    from stockscreener.scoring import service as scoring

    spec = OptimizerSpec.model_validate(
        {
            "universe": universe,
            "size": size,
            "research_run_id": research_run,
            "deep": deep,
            "deep_indicators": deep_indicators,
        }
    )

    async def _run() -> OptimizerRun | None:
        async with get_sessionmaker()() as db:
            pw = await scoring.get_profile(db, user_id, profile_id)
            run = OptimizerRun(
                user_id=user_id,
                profile_id=profile_id,
                model_version_id=pw.version.id,
                name=f"{pw.profile.name} v{pw.version.version} (command line)",
                spec=spec.model_dump(mode="json"),
                model_config_snapshot=pw.version.config,
                status="queued",
            )
            db.add(run)
            await db.commit()
            await execute(db, run.id)
            return await db.get(OptimizerRun, run.id)

    run = asyncio.run(_run())
    if run is None or run.status != "done":
        typer.secho(f"Failed: {run.error if run else 'not found'}", fg=typer.colors.RED, err=True)
        raise typer.Exit(1)
    typer.secho(f"Done: optimizer run {run.id}", fg=typer.colors.GREEN)
    if out:
        _write_optimizer(run.id, out)


def _write_optimizer(run_id: int, out: str) -> None:
    import json
    from pathlib import Path

    from stockscreener.db.models import OptimizerRun
    from stockscreener.research.report import dumps

    async def _get() -> OptimizerRun | None:
        async with get_sessionmaker()() as db:
            return await db.get(OptimizerRun, run_id)

    run = asyncio.run(_get())
    if run is None or run.status != "done":
        typer.secho("That run isn't finished.", fg=typer.colors.RED, err=True)
        raise typer.Exit(1)
    d = Path(out)
    d.mkdir(parents=True, exist_ok=True)
    (d / "summary.json").write_text(dumps(run.summary or {}))
    (d / "report.md").write_text(run.report or "")
    (d / "suggested_model.json").write_text(json.dumps(run.suggested_config or {}, indent=1))
    (d / "strategy.json").write_text(json.dumps(run.strategy or {}, indent=1))
    typer.echo(f"Wrote report.md, summary.json, suggested_model.json and strategy.json to {d}")


@optimize_app.command("export")
def optimize_export(run_id: int, out: str = typer.Option(".", help="Folder to write to.")) -> None:
    """Write a finished optimizer run's report, summary, suggested model and rules."""
    _write_optimizer(run_id, out)


autopilot_app = typer.Typer(help="Autopilot: the self-improving champion/challenger loop.")
app.add_typer(autopilot_app, name="autopilot")


@autopilot_app.command("export")
def autopilot_export(
    user_id: int = typer.Option(1, help="Whose Autopilot."),
    out: str = typer.Option("autopilot_export.json", help="File to write."),
) -> None:
    """Write everything needed to review Autopilot (same as the page's export button)."""
    import json
    from pathlib import Path

    from stockscreener.autopilot.export import build_export

    async def _run() -> dict[str, Any]:
        async with get_sessionmaker()() as db:
            return await build_export(db, user_id)

    data = asyncio.run(_run())
    Path(out).write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
    typer.echo(f"Wrote {out} ({Path(out).stat().st_size // 1024} KB)")


@autopilot_app.command("publish-review")
def autopilot_publish_review() -> None:
    """Commit the compact review file to the private GitHub repo now (REVIEW_GITHUB_*)."""
    _run_job("autopilot_review")


if __name__ == "__main__":
    app()

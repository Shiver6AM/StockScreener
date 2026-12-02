"""Admin command line. Run `stockscreener --help`."""

import asyncio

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


if __name__ == "__main__":
    app()

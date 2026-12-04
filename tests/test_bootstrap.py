from sqlalchemy import select

from moveme.bootstrap import main as bootstrap_accounts
from moveme.database import Base, create_database
from moveme.models import User


def test_bootstrap_creates_admin_and_optional_demo_accounts(
    monkeypatch, tmp_path, capsys
):
    database_url = f"sqlite:///{(tmp_path / 'bootstrap.db').as_posix()}"
    engine, session_factory = create_database(database_url)
    Base.metadata.create_all(engine)
    engine.dispose()
    monkeypatch.setenv("MOVEME_DATABASE_URL", database_url)
    monkeypatch.setenv("MOVEME_ADMIN_EMAIL", "administrator@example.test")
    monkeypatch.setenv("MOVEME_ADMIN_PASSWORD", "Strong-Admin-Pass-2026!")
    monkeypatch.setenv("MOVEME_DEMO_PASSWORD", "Strong-Demo-Pass-2026!")

    bootstrap_accounts()

    with session_factory() as session:
        accounts = session.scalars(select(User).order_by(User.role)).all()
        assert [(user.email, user.role) for user in accounts] == [
            ("administrator@example.test", "admin"),
            ("driver@moveme.test", "driver"),
            ("passenger@moveme.test", "passenger"),
        ]
    assert "Strong-Demo-Pass-2026!" not in capsys.readouterr().out
    engine.dispose()

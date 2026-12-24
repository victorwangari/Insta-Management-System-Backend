import click
from supabase import create_client

from app.extensions import db
from app.models import UserProfile


def register_commands(app):

    @app.cli.command("bootstrap-users")
    def bootstrap_users():
        """Invite the initial Owner and Receptionist accounts."""

        owner_email = "info@instacarpetcleaners.com"
        receptionist_email = "instacarpetcleaners@gmail.com"

        owner_name = click.prompt("Enter the owner's full name").strip()
        receptionist_name = click.prompt(
            "Enter the receptionist's full name"
        ).strip()

        if not owner_name or not receptionist_name:
            raise click.ClickException("Both full names are required.")

        if owner_email == receptionist_email:
            raise click.ClickException("The account emails must be different.")

        if db.session.scalar(db.select(UserProfile.id).limit(1)):
            raise click.ClickException(
                "Bootstrap refused: user profiles already exist."
            )

        click.echo("\nInitial accounts to be created:")
        click.echo(f"Owner: {owner_name} <{owner_email}>")
        click.echo(
            f"Receptionist: {receptionist_name} <{receptionist_email}>"
        )

        if click.prompt(
            "Type CREATE INITIAL USERS to confirm",
            default="",
            show_default=False,
        ) != "CREATE INITIAL USERS":
            raise click.ClickException("Bootstrap cancelled.")

        supabase_url = app.config.get("SUPABASE_URL")
        secret_key = app.config.get("SUPABASE_SECRET_KEY")

        if not supabase_url or not secret_key:
            raise click.ClickException(
                "SUPABASE_URL and SUPABASE_SECRET_KEY must be configured."
            )

        supabase = create_client(supabase_url, secret_key)
        invited_users = []

        accounts = [
            (owner_email, owner_name, "owner"),
            (receptionist_email, receptionist_name, "receptionist"),
        ]

        try:
            for email, full_name, role in accounts:
                response = supabase.auth.admin.invite_user_by_email(email)

                user = response.user
                if not user or not user.id:
                    raise RuntimeError(
                        f"Supabase returned no user ID for {email}."
                    )

                invited_users.append((user.id, email, full_name, role))

        except Exception as exc:
            cleanup_failed = []

            for user_id, email, _, _ in invited_users:
                try:
                    supabase.auth.admin.delete_user(user_id)
                except Exception:
                    cleanup_failed.append(email)

            message = (
                f"Invitation failed ({type(exc).__name__}). "
                "Previously invited users were cleaned up."
            )

            if cleanup_failed:
                message += (
                    " WARNING: Could not clean up: "
                    + ", ".join(cleanup_failed)
                )

            raise click.ClickException(message) from exc

        try:
            for user_id, email, full_name, role in invited_users:
                db.session.add(
                    UserProfile(
                        supabase_user_id=user_id,
                        full_name=full_name,
                        email=email,
                        role=role,
                        is_active=True,
                    )
                )

            db.session.commit()

        except Exception as exc:
            db.session.rollback()

            cleanup_failed = []

            for user_id, email, _, _ in invited_users:
                try:
                    supabase.auth.admin.delete_user(user_id)
                except Exception:
                    cleanup_failed.append(email)

            message = (
                f"Profile creation failed ({type(exc).__name__})."
            )

            if cleanup_failed:
                message += (
                    " WARNING: Could not clean up Auth users: "
                    + ", ".join(cleanup_failed)
                )
            else:
                message += " Invited Auth users were deleted."

            raise click.ClickException(message) from exc

        click.echo("\nInitial accounts created successfully.")
        click.echo(f"Owner: {owner_email}")
        click.echo(f"Receptionist: {receptionist_email}")

    @app.cli.command("set-account-passwords")
    def set_account_passwords():
        """Set passwords for the initial Owner and Receptionist accounts."""

        accounts = [
            ("info@instacarpetcleaners.com", "owner"),
            ("instacarpetcleaners@gmail.com", "receptionist"),
        ]

        supabase_url = app.config.get("SUPABASE_URL")
        secret_key = app.config.get("SUPABASE_SECRET_KEY")

        if not supabase_url or not secret_key:
            raise click.ClickException(
                "SUPABASE_URL and SUPABASE_SECRET_KEY must be configured."
            )

        profiles = {}

        for email, expected_role in accounts:
            profile = db.session.scalar(
                db.select(UserProfile).where(UserProfile.email == email)
            )

            if not profile:
                raise click.ClickException(
                    f"No application profile found for {email}."
                )

            if profile.role != expected_role or not profile.is_active:
                raise click.ClickException(
                    f"Unexpected role or inactive account: {email}."
                )

            if not profile.supabase_user_id:
                raise click.ClickException(
                    f"Missing Supabase user ID for {email}."
                )

            profiles[email] = profile

        click.echo("\nExisting accounts verified:")
        click.echo("Owner: info@instacarpetcleaners.com")
        click.echo("Receptionist: instacarpetcleaners@gmail.com")

        if click.prompt(
            "Type SET INITIAL PASSWORDS to continue",
            default="",
            show_default=False,
        ) != "SET INITIAL PASSWORDS":
            raise click.ClickException("Password setup cancelled.")

        passwords = {}

        for email, _ in accounts:
            click.echo(f"\nSet password for {email}")

            password = click.prompt(
                "New password",
                hide_input=True,
                confirmation_prompt="Confirm new password",
            )

            if len(password) < 12:
                raise click.ClickException(
                    "Passwords must contain at least 12 characters. "
                    "No account passwords have been changed."
                )

            passwords[email] = password

        if passwords[accounts[0][0]] == passwords[accounts[1][0]]:
            raise click.ClickException(
                "Use different passwords for the two accounts."
            )

        supabase = create_client(supabase_url, secret_key)

        updated = []

        try:
            for email, _ in accounts:
                profile = profiles[email]

                supabase.auth.admin.update_user_by_id(
                    profile.supabase_user_id,
                    {
                        "password": passwords[email],
                        "email_confirm": True,
                    },
                )

                updated.append(email)

        except Exception as exc:
            message = (
                f"Password update failed ({type(exc).__name__}). "
                f"Successfully updated: {len(updated)} of 2 accounts."
            )

            raise click.ClickException(message) from exc

        click.echo("\nBoth account passwords were set successfully.")
        click.echo("Owner: info@instacarpetcleaners.com")
        click.echo("Receptionist: instacarpetcleaners@gmail.com")
        click.echo("Both email addresses are confirmed in Supabase.")

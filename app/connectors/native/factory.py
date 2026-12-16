"""Which Action class runs an action of a native connector."""

from app.connectors.address_guard import AddressGuard
from app.connectors.manifest import ActionSpec, ConnectorManifest
from app.connectors.native.base import NativeAction
from app.connectors.native.imap_actions import IMAP_ACTIONS
from app.connectors.native.sftp_actions import SFTP_ACTIONS
from app.connectors.native.smtp_actions import SMTP_ACTIONS
from app.connectors.native.sql_actions import SQL_ACTIONS


def native_action(manifest: ConnectorManifest, name: str, spec: ActionSpec, guard: AddressGuard) -> NativeAction:
    kinds = {"sftp": SFTP_ACTIONS, "imap": IMAP_ACTIONS, "smtp": SMTP_ACTIONS}.get(manifest.driver, SQL_ACTIONS)
    if name not in kinds:
        raise ValueError(f"{manifest.connector}: no native action {name!r} (known: {', '.join(kinds)})")
    return kinds[name](manifest, name, spec, guard)

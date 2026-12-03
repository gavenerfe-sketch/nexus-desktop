from __future__ import annotations

import os

PROVIDER_CREDENTIAL_TARGETS = {
    "groq": "N.E.X.U.S./GroqApiKey",
    "openai": "N.E.X.U.S./OpenAIApiKey",
}


def _credential_target(provider: str) -> str:
    normalized_provider = provider.strip().casefold()
    try:
        return PROVIDER_CREDENTIAL_TARGETS[normalized_provider]
    except KeyError as error:
        raise ValueError(f"Unsupported API-key provider: {provider}") from error


def get_provider_api_key(provider: str) -> str | None:
    """Prefer the process environment, then read the current user's Windows vault."""
    normalized_provider = provider.strip().casefold()
    target = _credential_target(normalized_provider)
    environment_key = os.environ.get(f"{normalized_provider.upper()}_API_KEY")
    if environment_key:
        return environment_key
    try:
        import pywintypes
        import win32cred
    except ImportError as error:
        raise RuntimeError(
            "Reading a saved API key requires pywin32 on Windows."
        ) from error

    try:
        credential = win32cred.CredRead(
            target, win32cred.CRED_TYPE_GENERIC
        )
    except pywintypes.error as error:
        if error.args and error.args[0] == 1168:
            return None
        raise RuntimeError(
            f"Could not read the {normalized_provider} API key from Windows "
            f"Credential Manager: {error}"
        ) from error
    credential_blob = credential.get("CredentialBlob")
    if isinstance(credential_blob, bytes):
        return credential_blob.decode("utf-8")
    if isinstance(credential_blob, str):
        return credential_blob
    raise RuntimeError("The saved Groq API key has an unsupported credential format.")


def save_provider_api_key(provider: str, api_key: str) -> None:
    normalized_provider = provider.strip().casefold()
    target = _credential_target(normalized_provider)
    normalized_key = api_key.strip()
    if not normalized_key:
        raise ValueError("Enter a non-empty Groq API key.")
    try:
        import pywintypes
        import win32cred
    except ImportError as error:
        raise RuntimeError(
            "Secure API-key storage requires pywin32 on Windows."
        ) from error

    try:
        win32cred.CredWrite(
            {
                "Type": win32cred.CRED_TYPE_GENERIC,
                "TargetName": target,
                "CredentialBlob": normalized_key,
                "Persist": win32cred.CRED_PERSIST_LOCAL_MACHINE,
                "UserName": f"N.E.X.U.S. ({normalized_provider})",
            },
            0,
        )
    except pywintypes.error as error:
        raise RuntimeError(
            f"Could not save the {normalized_provider} API key in Windows "
            f"Credential Manager: {error}"
        ) from error


def delete_provider_api_key(provider: str) -> None:
    normalized_provider = provider.strip().casefold()
    target = _credential_target(normalized_provider)
    try:
        import pywintypes
        import win32cred
    except ImportError as error:
        raise RuntimeError(
            "Secure API-key storage requires pywin32 on Windows."
        ) from error
    try:
        win32cred.CredDelete(
            target, win32cred.CRED_TYPE_GENERIC, 0
        )
    except pywintypes.error as error:
        if error.args and error.args[0] == 1168:
            return
        raise RuntimeError(
            f"Could not delete the {normalized_provider} API key from Windows "
            f"Credential Manager: {error}"
        ) from error


def get_groq_api_key() -> str | None:
    return get_provider_api_key("groq")


def save_groq_api_key(api_key: str) -> None:
    save_provider_api_key("groq", api_key)


def delete_groq_api_key() -> None:
    delete_provider_api_key("groq")

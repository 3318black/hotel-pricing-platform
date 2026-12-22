"""Journalisation structurée JSON, corrélée à la trace OpenTelemetry (§5.6).

Champs interdits dans les journaux : mot de passe, jeton, e-mail, nom de client,
numéro de carte. Le processeur de rédaction les remplace avant émission — la
discipline humaine ne suffit pas, et un journal fuité est définitif.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any

import structlog

if TYPE_CHECKING:
    from structlog.types import EventDict, WrappedLogger

REDACTED = "***"

# Rédaction par nom de clé : comparaison sur le nom normalisé en minuscules.
SENSITIVE_KEY_PARTS: frozenset[str] = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "token",
        "api_key",
        "apikey",
        "authorization",
        "cookie",
        "session",
        "credential",
        "private_key",
        "salt",
        "email",
        "guest_name",
        "customer_name",
        "first_name",
        "last_name",
        "phone",
        "card",
        "pan",
        "iban",
        "dsn",
    }
)

# Rédaction par motif : attrape les valeurs sensibles glissées dans un message
# libre, là où la rédaction par clé est aveugle.
SENSITIVE_VALUE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"),  # adresse e-mail
    re.compile(r"\b(?:\d[ -]*?){13,19}\b"),  # numéro de carte
    re.compile(r"\b[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),  # JWT
    re.compile(r"(?<=://)[^:@/\s]+:[^@/\s]+(?=@)"),  # identifiants dans une URL
)

MAX_REDACTION_DEPTH = 6


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return any(part in lowered for part in SENSITIVE_KEY_PARTS)


def _redact_value(value: Any, depth: int) -> Any:
    if depth > MAX_REDACTION_DEPTH:
        return REDACTED
    if isinstance(value, str):
        for pattern in SENSITIVE_VALUE_PATTERNS:
            value = pattern.sub(REDACTED, value)
        return value
    if isinstance(value, dict):
        return {
            key: REDACTED if _is_sensitive_key(str(key)) else _redact_value(item, depth + 1)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set)):
        return [_redact_value(item, depth + 1) for item in value]
    return value


def redact_sensitive_fields(_logger: WrappedLogger, _name: str, event_dict: EventDict) -> EventDict:
    """Remplace les champs sensibles par `***`, en profondeur.

    Args:
        _logger: Journal sous-jacent, inutilisé.
        _name: Nom de la méthode appelée, inutilisé.
        event_dict: Événement en cours de construction.

    Returns:
        L'événement expurgé.
    """
    return {
        key: REDACTED if _is_sensitive_key(str(key)) else _redact_value(value, 0)
        for key, value in event_dict.items()
    }


def add_trace_context(_logger: WrappedLogger, _name: str, event_dict: EventDict) -> EventDict:
    """Joint `trace_id` et `span_id` OpenTelemetry lorsqu'une trace est active.

    Args:
        _logger: Journal sous-jacent, inutilisé.
        _name: Nom de la méthode appelée, inutilisé.
        event_dict: Événement en cours de construction.

    Returns:
        L'événement enrichi, inchangé hors contexte de trace.
    """
    try:
        # Import différé : OpenTelemetry n'est pas installé hors de l'API
        # (worker de démonstration, scripts, tests unitaires du moteur).
        from opentelemetry import trace  # noqa: PLC0415
    except ImportError:
        return event_dict

    span = trace.get_current_span()
    span_context = span.get_span_context()
    if not span_context.is_valid:
        return event_dict

    event_dict["trace_id"] = format(span_context.trace_id, "032x")
    event_dict["span_id"] = format(span_context.span_id, "016x")
    return event_dict


def configure_logging(env: str = "local", log_level: str = "INFO") -> None:
    """Configure `structlog` en JSON une ligne pour tout le processus.

    Args:
        env: Environnement d'exécution. Le rendu console coloré n'est utilisé
            qu'en local, où un humain lit les journaux en direct.
        log_level: Niveau minimal émis.
    """
    renderer: Any = (
        structlog.dev.ConsoleRenderer() if env == "local" else structlog.processors.JSONRenderer()
    )

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            add_trace_context,
            redact_sensitive_fields,
            structlog.processors.StackInfoRenderer(),
            structlog.processors.dict_tracebacks,
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            logging.getLevelNamesMapping()[log_level]
        ),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    """Retourne un journal lié au module appelant.

    Args:
        name: Nom du module, généralement `__name__`.

    Returns:
        Le journal structuré correspondant.
    """
    logger: structlog.stdlib.BoundLogger = structlog.get_logger(name)
    return logger

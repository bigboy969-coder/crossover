"""Crossover backend package.

Sets up Crossover's own log lines (logger "crossover" and its children) before any other
module loads, so startup messages, such as the OddsPapi settings in use, appear in the
server output. Never log secrets (the OddsPapi key) through these loggers.
"""
import logging

_log = logging.getLogger("crossover")
if not _log.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(levelname)s:     %(name)s - %(message)s"))
    _log.addHandler(_handler)
    _log.setLevel(logging.INFO)

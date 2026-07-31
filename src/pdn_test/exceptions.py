"""Exception hierarchy for the PDN test package.

All package exceptions derive from :class:`PdnTestError` so callers can catch
the whole family with one clause without ever writing a bare ``except:``.
"""


class PdnTestError(Exception):
    """Base class for every error raised by this package."""


class ConfigError(PdnTestError):
    """A configuration file is missing, malformed, or fails validation."""


class InstrumentError(PdnTestError):
    """An instrument returned an error or behaved unexpectedly."""


class ConnectionError(InstrumentError):  # noqa: A001 - name mandated by the spec;
    """Could not open or lost the connection to an instrument.

    Deliberately shadows the builtin of the same name *within this package's
    namespace only*; import it qualified (``exceptions.ConnectionError``) or
    aliased where the builtin is also needed.
    """


class SafetyLimitExceeded(PdnTestError):
    """A requested operation would violate a configured safety limit.

    Raised *before* the operation is applied to hardware — for example a load
    step whose reflected current into +3V6 exceeds the configured budget.
    """


class AcquisitionError(InstrumentError):
    """A waveform or reading could not be acquired or failed sanity checks."""

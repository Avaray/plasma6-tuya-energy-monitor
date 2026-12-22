# `tuya` module

Login and request-signing layer for the Tuya mobile API, copied from
`ha-ledvance-tuya-resync-localkey/pyscript_modules/tuya/` by FlagX
(https://github.com/racinmat/ha-ledvance-tuya-resync-localkey; MIT license,
see `LICENSE` in this directory).

Adaptations relative to the original:

- relative imports (`from .const import ...`, `from .exceptions import ...`),
- `Europe/Warsaw` timezone (docs/TUYA_API.md §4),
- country code `48` passed in from outside via the `TuyaAPI(..., country_code=48)`
  constructor,
- `_handle()` in `api.py` forwards `errorCode` and `errorMsg` in the exception
  message (`InvalidUserSession`, `InvalidAuthentication`, `ValueError`) and
  safely handles unexpected responses (missing fields / non-dict), so that
  `cloud.py` can recognize `REQUEST_TOO_FREQUENTLY`, `API_NOT_FOUND`,
  `ILLEGAL_ACCESS` and `USER_PASSWD_WRONG`,
- `_api()` uses `timeout=15.0` (`TuyaAPI` constructor parameter) and propagates
  `InvalidUserSession` when `do_not_relogin=True` (instead of returning `None`).

Check the connection to the real cloud with: `scripts/dev.sh probe-cloud`.

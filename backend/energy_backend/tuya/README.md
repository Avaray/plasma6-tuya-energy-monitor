# Moduł `tuya`

Warstwa logowania i podpisywania zapytań do mobilnego API Tuya, skopiowana z
`ha-ledvance-tuya-resync-localkey/pyscript_modules/tuya/` (licencja MIT, zob.
`LICENSE` w tym katalogu).

Zastosowane dostosowania względem oryginału:
- importy względne (`from .const import ...`, `from .exceptions import ...`),
- strefa czasowa `Europe/Warsaw` (docs/TUYA_API.md §4),
- kod kraju `48` przekazywany z zewnątrz przez konstruktor `TuyaAPI(..., country_code=48)`,
- `_handle()` w `api.py` przekazuje `errorCode` i `errorMsg` w treści wyjątku
  (`InvalidUserSession`, `InvalidAuthentication`, `ValueError`) oraz bezpiecznie
  obsługuje nieoczekiwane odpowiedzi (brak pól / nie-słownik), dzięki czemu
  `cloud.py` potrafi rozpoznać `REQUEST_TOO_FREQUENTLY`, `API_NOT_FOUND`,
  `ILLEGAL_ACCESS` i `USER_PASSWD_WRONG`,
- `_api()` używa `timeout=15.0` (parametr konstruktora `TuyaAPI`) i przekazuje
  dalej `InvalidUserSession`, gdy `do_not_relogin=True` (zamiast zwracać `None`).

Sprawdzenie połączenia z prawdziwą chmurą: `scripts/dev.sh probe-cloud`.

# Pobieranie zużycia energii z gniazdka LEDVANCE / Tuya

Dokumentacja dla osoby rozwijającej projekt zdobywania danych o zużyciu energii w domu i obliczania jej kosztów.

Projekt korzysta z **nieoficjalnego mobilnego API Tuya**, tego samego, z którego korzysta aplikacja LEDVANCE SMART+. Dzięki temu dane historyczne (godziny, dni, miesiące, rok, suma całkowita) pobieramy z chmury Tuya, bez konieczności ciągłego lokalnego pomiaru i bez własnego loggera działającego 24/7.

> Uwaga: to nie jest oficjalne API producenta. Nazwy akcji, limity i sposób logowania mogą się zmienić bez zapowiedzi. Kod trzeba traktować jako integrację nieoficjalną i odporną na błędy sieci oraz limity zapytań.

---

## 1. Co udało się ustalić

### Urządzenie

- Testowane urządzenie: **LEDVANCE AC28208** (smart plug z pomiarem energii).
- Urządzenie jest sparowane z aplikacją LEDVANCE SMART+ i działa w sieci domowej.
- Do pobierania statystyk z chmury potrzebny jest głównie `devId` urządzenia.
- Adres IP w sieci lokalnej i `local_key` są potrzebne tylko do komunikacji lokalnej (np. TinyTuya), **nie są potrzebne** do pobierania statystyk z chmury.

### Gdzie są dane historyczne

- Historia zużycia **nie jest przechowywana w samym gniazdku**.
- Gniazdko raportuje przyrosty energii do chmury Tuya.
- Aplikacja mobilna pobiera wykresy i sumy z chmury przez mobilne API.
- Dlatego po zalogowaniu na konto LEDVANCE/Tuya możemy pobrać te same statystyki programowo.

### Najważniejszy parametr: DP 17

W urządzeniu Tuya dane są opisane jako tzw. Data Points (DP).

Dla tego gniazdka:

| DP | Znaczenie | Uwagi |
|---:|---|---|
| 1 | włącz / wyłącz | stan przekaźnika |
| 17 | `add_ele` | przyrost energii raportowany do chmury; to ten DP używamy w statystykach |
| 18 | prąd | odczyt lokalny; potwierdzona skala `mA` (`/ 1000`, np. `146` → `0,146 A`) |
| 19 | moc | odczyt lokalny; potwierdzona skala `0,1 W` (`/ 10`, np. `265` → `26,5 W`) |
| 20 | napięcie | odczyt lokalny; potwierdzona skala `0,1 V` (`/ 10`, np. `2428` → `242,8 V`); gniazdko potrafi wysłać częściową odpowiedź bez DP 20 (tylko zmienione DP) |

W statystykach chmurowych używamy:

```python
"dpId": 17
"type": "sum"
```

Wyniki statystyk są zwracane w **kWh**, jako stringi, np. `"0.04"`, czyli 0,04 kWh = 40 Wh.

Ważna konsekwencja: chmura zaokrągla wyniki do `0.01 kWh`, czyli **10 Wh**. Przy małym obciążeniu, np. 20-40 W, dane godzinowe będą skakać grubymi krokami. Do raportów dziennych, tygodniowych i miesięcznych to wystarcza. Do dokładnego pomiaru co kilka sekund potrzebny byłby osobny pomiar lokalny.

---

## 2. Które pliki z repozytorium są potrzebne

Bazą jest repozytorium:

```text
https://github.com/FlagX/ha-ledvance-tuya-resync-localkey
```

Nie potrzebujemy całego repozytorium do samego pobierania statystyk. Potrzebna jest tylko warstwa logowania i podpisywania zapytań do mobilnego API Tuya.

### Pliki wymagane

```text
pyscript_modules/
  tuya/
    __init__.py
    api.py
    const.py
    exceptions.py
```

Znaczenie plików:

| Plik | Po co jest |
|---|---|
| `pyscript_modules/tuya/api.py` | główna klasa `TuyaAPI`; logowanie, podpisywanie zapytań HMAC, obsługa sesji, metoda `_api()` |
| `pyscript_modules/tuya/const.py` | stałe: endpoint API, client ID, secret key aplikacji OEM, user agent, kod kraju, device ID aplikacji |
| `pyscript_modules/tuya/exceptions.py` | wyjątki używane przez `api.py`, np. błędne logowanie i wygasła sesja |
| `pyscript_modules/tuya/__init__.py` | plik pakietu Pythona; zostawić, nawet jeśli pusty |

### Pliki opcjonalne / pomocnicze

| Plik | Czy potrzebny |
|---|---|
| `print-local-keys.py` | opcjonalny; przydatny do odkrycia urządzeń na koncie, ich `devId` oraz `local_key` |
| `energia_wszystko.py` | nasz skrypt raportujący; generuje pliki `dzis.txt`, `wczoraj.txt`, `tydzien.txt`, `miesiac.txt`, `rok.txt`, `total.txt` |
| `statystyki.py` | skrypt testowy do sprawdzania pojedynczych akcji API |
| `energia.py` | wcześniejsza wersja raportu dla jednego okresu; przy częstym uruchamianiu może powodować limit logowania |

### Pliki niepotrzebne do statystyk

| Plik / katalog | Dlaczego nie |
|---|---|
| `pyscript/sync_tuya_keys.py` | to integracja pod Home Assistant / pyscript; nie jest potrzebna do samodzielnego skryptu |
| pliki związane wyłącznie z Home Assistant | projekt raportów działa jako zwykły skrypt Python |
| lokalny logger CSV | niepotrzebny, jeśli wystarczą statystyki z chmury |

### Minimalna struktura projektu

```text
projekt-energii/
  README.md
  energia_wszystko.py
  pyscript_modules/
    tuya/
      __init__.py
      api.py
      const.py
      exceptions.py
```

Opcjonalnie, do pierwszego rozpoznania urządzeń:

```text
  print-local-keys.py
```

---

## 3. Wymagania

- Python 3
- konto LEDVANCE SMART+ / Tuya z dodanym gniazdkiem
- dostęp do internetu
- biblioteki Python:
  - `requests`
  - `pycryptodome`

Instalacja bez venv, tak jak było robione w projekcie:

```bash
pip3 install --break-system-packages requests pycryptodome
```

Jeśli projekt będzie rozwijany dalej przez inne osoby, warto rozważyć normalne środowisko wirtualne, ale obecny sposób działania tego nie wymaga.

---

## 4. Konfiguracja

### Dane logowania

Skrypt czyta dane logowania ze zmiennych środowiskowych:

```bash
export LEDVANCE_USERNAME="twoj@email"
export LEDVANCE_PASSWORD="twoje-haslo"
```

Można je dopisać do `~/.bashrc`, a potem przeładować:

```bash
. ~/.bashrc
```

Jeśli zmienne nie są ustawione, skrypt zapyta o email i hasło interaktywnie.

> Nie commituj prawdziwego hasła, `local_key` ani innych sekretów do repozytorium.

### Kod kraju

W oryginalnym `const.py` jest:

```python
TUYA_COUNTRY_CODE = 43
```

To kod Austrii. Dla Polski używamy **48**. W naszych skryptach przekazujemy to wprost do konstruktora:

```python
api = TuyaAPI(username, password, country_code=48)
```

Dzięki temu nie trzeba modyfikować biblioteki tylko dla kodu kraju.

### Strefa czasowa

W `api.py` oryginalnie występuje strefa:

```text
America/Sao_Paulo
```

Zmieniliśmy ją na:

```bash
sed -i 's#America/Sao_Paulo#Europe/Warsaw#' pyscript_modules/tuya/api.py
```

W testach godziny i tak wychodziły zgodne z czasem polskim, prawdopodobnie serwer bierze strefę urządzenia/konta, ale `Europe/Warsaw` jest poprawniejszą wartością dla tego projektu.

### ID urządzenia

W skryptach trzeba ustawić `DEV_ID`, czyli identyfikator gniazdka w chmurze Tuya:

```python
DEV_ID = "TU_WPISZ_DEV_ID_GNIAZDKA"
```

`devId` można znaleźć m.in. przez `print-local-keys.py`, który po zalogowaniu listuje urządzenia na koncie.

---

## 5. Jak działa biblioteka

Najważniejsza klasa to `TuyaAPI` z pliku:

```python
from pyscript_modules.tuya.api import TuyaAPI
```

Tworzenie obiektu i logowanie:

```python
api = TuyaAPI(username, password, country_code=48)
api.login()
```

Po zalogowaniu biblioteka przechowuje identyfikator sesji (`sid`) i dokleja go do kolejnych zapytań.

Do wywoływania akcji mobilnego API używamy metody:

```python
wynik = api._api({"action": "NAZWA_AKCJI"}, dane_jako_slownik)
```

Metoda `_api()`:

1. zamienia `action` na parametr `a`,
2. dobiera wersję API dla akcji albo używa wersji domyślnej,
3. dokleja parametry aplikacji mobilnej, np. `clientId`, `deviceId`, `appVersion`, `timeZoneId`,
4. dokleja `sid`, jeśli zapytanie wymaga zalogowania,
5. podpisuje zapytanie,
6. wysyła `POST` na endpoint:

```text
https://a1.tuyaeu.com/api.json
```

7. jeśli sesja wygasła, próbuje zalogować się ponownie.

Endpoint `a1.tuyaeu.com` jest europejski. Dla innych regionów Tuya używa innych hostów, ale ten projekt działa na koncie europejskim.

---

## 6. Akcje API do statystyk energii

Wszystkie poniższe akcje dotyczą `dpId = 17` i `type = "sum"`.

### Suma całkowita

Akcja:

```text
tuya.m.dp.stat.total
```

Parametry:

```python
{
    "devId": DEV_ID,
    "dpId": 17,
    "type": "sum",
}
```

Przykładowa odpowiedź:

```json
{
  "time": 1707841280,
  "total": "0.04"
}
```

Interpretacja: od początku zebrano `0.04 kWh`.

### Dni w zakresie dat

Akcja:

```text
tuya.m.dp.stat.days.list
```

Parametry:

```python
{
    "devId": DEV_ID,
    "dpId": 17,
    "type": "sum",
    "startDay": "20261201",
    "endDay": "20261220",
}
```

Format dat: `YYYYMMDD`.

Przykładowa odpowiedź:

```json
{
  "days": ["12-20"],
  "total": "0.04",
  "values": ["0.04"]
}
```

Uwagi:

- `days` i `values` są listami o tej samej długości.
- Dni bez danych mogą nie wystąpić w odpowiedzi.
- Jeśli urządzenie zostało dodane dziś, wcześniejsze dni mogą być puste albo nieobecne.
- Do raportu tygodniowego pobieramy ostatnie 7 dni jako zakres dat.
- Do raportu miesięcznego pobieramy zakres od pierwszego dnia miesiąca do dziś.

### Godziny dla jednego dnia

Akcja:

```text
tuya.m.dp.rang.stat.hour.list
```

Parametry:

```python
{
    "devId": DEV_ID,
    "dpId": 17,
    "type": "sum",
    "date": "20261220",
    "auto": 1,
}
```

Przykładowa odpowiedź:

```json
{
  "2026122014": "0.02",
  "2026122015": "0.03"
}
```

Interpretacja kluczy:

```text
2026122014 = 2026-12-20, godzina 14:00
2026122015 = 2026-12-20, godzina 15:00
```

Uwaga o zaokrągleniach: suma godzin może minimalnie różnić się od sumy dziennej, np. godziny `0.02 + 0.03 = 0.05`, a dzień `0.04`. To efekt zaokrąglania każdej wartości do `0.01 kWh`.

### Miesiące w zakresie

Akcja:

```text
tuya.m.dp.rang.stat.month.list
```

Parametry:

```python
{
    "devId": DEV_ID,
    "dpId": 17,
    "type": "sum",
    "startMonth": "202601",
    "endMonth": "202612",
    "auto": 1,
}
```

Format miesięcy: `YYYYMM`.

Przykładowa odpowiedź:

```json
{
  "min": "202612",
  "result": {
    "202601": "0",
    "202602": "0",
    "202612": "0.04"
  }
}
```

Do raportu rocznego pobieramy miesiące od stycznia do grudnia bieżącego roku i pomijamy miesiące zerowe w wydruku, ale wliczamy je do sumy.

Potwierdzone na prawdziwym koncie (`probe-cloud`, 2026-12-21): pole `min` wskazuje pierwszy miesiąc z danymi (`"202612"`), natomiast wszystkie wcześniejsze miesiące w `result` mają wartość `"0"`.

---

## 7. Jak liczyć zużycie i koszt

API zwraca energię w **kWh** jako string. Najpierw konwertujemy na `float`:

```python
kwh = float(wartosc_z_api)
```

Przeliczenie na Wh:

```python
wh = kwh * 1000
```

Koszt:

```python
koszt_pln = kwh * cena_za_kwh
```

Przykład: cena `1.30 PLN/kWh`, zużycie `0.04 kWh`:

```text
0.04 * 1.30 = 0.052 PLN, po zaokrągleniu 0.05 PLN
```

Formatowanie używane w raportach:

```python
f"{etykieta}: {kwh:.2f} kWh ({kwh * 1000:.0f} Wh), koszt {kwh * cena:.2f} PLN"
```

Przykładowa linia:

```text
2026-12-20: 0.04 kWh (40 Wh), koszt 0.05 PLN
```

### Co można liczyć

Na podstawie pobranych danych można policzyć m.in.:

- zużycie dzisiaj,
- zużycie wczoraj,
- zużycie w ostatnich 7 dniach,
- zużycie w bieżącym miesiącu,
- zużycie w bieżącym roku,
- zużycie od początku działania urządzenia,
- koszt dla każdego z powyższych okresów,
- rozbicie dzisiejszego zużycia na godziny,
- średnie dzienne zużycie w tygodniu/miesiącu,
- prognozę kosztu miesięcznego na podstawie średniej dziennej,
- porównanie miesięcy w roku.

Przykład średniej i prognozy:

```python
srednia_dzienna_kwh = suma_miesiaca_kwh / liczba_dni_z_danymi
prognoza_miesiaca_kwh = srednia_dzienna_kwh * liczba_dni_w_miesiacu
prognoza_kosztu = prognoza_miesiaca_kwh * cena_za_kwh
```

Trzeba uważać na dni bez danych: brak dnia w odpowiedzi API nie zawsze znaczy dokładnie zero w sensie fizycznym, może też oznaczać, że urządzenie nie było jeszcze dodane do konta albo nie raportowało danych.

---

## 8. Gotowy skrypt raportów

Główny skrypt projektu to:

```bash
python3 energia_wszystko.py --cena 1.30
```

Działa tak:

1. loguje się raz,
2. pobiera dane dla dziś i godzin,
3. pobiera wczoraj,
4. pobiera ostatnie 7 dni,
5. pobiera bieżący miesiąc,
6. pobiera bieżący rok,
7. pobiera sumę całkowitą,
8. zapisuje wyniki do plików tekstowych.

Pliki wynikowe:

```text
dzis.txt
wczoraj.txt
tydzien.txt
miesiac.txt
rok.txt
total.txt
```

Przykładowy wynik:

```text
--- dzis.txt
2026-12-20: 0.04 kWh (40 Wh), koszt 0.05 PLN
  14:00  0.02 kWh
  15:00  0.03 kWh
--- wczoraj.txt
2026-12-19: 0.00 kWh (0 Wh), koszt 0.00 PLN
--- tydzien.txt
12-20: 0.04 kWh (40 Wh), koszt 0.05 PLN
Razem 7 dni: 0.04 kWh (40 Wh), koszt 0.05 PLN
--- miesiac.txt
12-20: 0.04 kWh (40 Wh), koszt 0.05 PLN
Razem miesiąc: 0.04 kWh (40 Wh), koszt 0.05 PLN
--- rok.txt
2026-12: 0.04 kWh (40 Wh), koszt 0.05 PLN
Razem rok: 0.04 kWh (40 Wh), koszt 0.05 PLN
--- total.txt
Od początku: 0.04 kWh (40 Wh), koszt 0.05 PLN
```

Cena jest parametrem `--cena`. Jeśli jej nie podamy, raport pokaże tylko kWh i Wh.

---

## 9. Limit zapytań: bardzo ważne

Tuya ogranicza częstotliwość logowania. Przy uruchamianiu osobnego skryptu dla każdego okresu, np. w pętli:

```bash
for okres in dzis wczoraj tydzien miesiac rok total; do
    python3 energia.py "$okres" --cena 1.10 | tee "$okres.txt"
done
```

pojawił się błąd:

```text
REQUEST_TOO_FREQUENTLY_PLEASE_TRY_AGAIN_LATER
```

Powód: każde uruchomienie logowało się od nowa. Kilka logowań w kilka sekund przekracza limit.

Zasady dla dalszego rozwoju:

- logować się raz na jedno uruchomienie programu,
- pobierać wszystkie potrzebne okresy w jednym procesie,
- robić krótkie pauzy między zapytaniami, w naszym skrypcie `PAUZA = 2` sekundy,
- nie uruchamiać raportu co minutę,
- cron co godzinę albo raz dziennie jest bezpieczny,
- po błędzie limitu odczekać co najmniej minutę.

Przykład crona co godzinę:

```cron
0 * * * * cd /home/dav/PROJECTS/gniazdo/ha-ledvance-tuya-resync-localkey && LEDVANCE_USERNAME="twoj@email" LEDVANCE_PASSWORD="twoje-haslo" /usr/bin/python3 energia_wszystko.py --cena 1.30 >> energia.log 2>&1
```

Ścieżkę i dane logowania trzeba dostosować do własnego środowiska.

---

## 10. Odkrywanie urządzeń na koncie

Jeśli nie znamy `devId`, można użyć skryptu z repozytorium:

```bash
python3 print-local-keys.py
```

Skrypt:

1. pyta o email i hasło albo czyta zmienne środowiskowe,
2. loguje się do mobilnego API,
3. pobiera grupy/lokalizacje,
4. listuje urządzenia,
5. wypisuje nazwę, `device id` i `local key`.

Do statystyk potrzebujemy `device id`. `local key` jest sekretem do komunikacji lokalnej i nie należy go publikować. Jeśli `local_key` wycieknie, można go zmienić przez ponowne sparowanie urządzenia.

Uwaga: `print-local-keys.py` w oryginalnej wersji może używać kodu kraju z `const.py`. Jeśli logowanie nie działa dla Polski, trzeba ustawić kod kraju na `48` albo przekazać go analogicznie jak w naszych skryptach.

---

## 11. Minimalny przykład użycia API

Poniższy przykład pokazuje samą ideę pobrania sumy całkowitej i dni z zakresu:

```python
#!/usr/bin/env python3

import getpass
import os

from pyscript_modules.tuya.api import TuyaAPI

DEV_ID = "TU_WPISZ_DEV_ID_GNIAZDKA"

username = os.getenv("LEDVANCE_USERNAME") or input("Email LEDVANCE: ")
password = os.getenv("LEDVANCE_PASSWORD") or getpass.getpass("Hasło LEDVANCE: ")

api = TuyaAPI(username, password, country_code=48)
api.login()

total = api._api(
    {"action": "tuya.m.dp.stat.total"},
    {"devId": DEV_ID, "dpId": 17, "type": "sum"},
)
print("Total kWh:", float(total["total"]))

dni = api._api(
    {"action": "tuya.m.dp.stat.days.list"},
    {
        "devId": DEV_ID,
        "dpId": 17,
        "type": "sum",
        "startDay": "20261201",
        "endDay": "20261220",
    },
)
print(dni)
```

---

## 12. Możliwe błędy i interpretacja

| Objaw | Prawdopodobna przyczyna | Co zrobić |
|---|---|---|
| `REQUEST_TOO_FREQUENTLY_PLEASE_TRY_AGAIN_LATER` | za częste logowanie | odczekać, logować się raz, dodać pauzy, rzadziej uruchamiać |
| błąd logowania | zły email/hasło albo zły kod kraju | sprawdzić dane, dla Polski użyć `country_code=48` |
| pusta lista dni | brak danych w zakresie albo urządzenie dopiero dodane | sprawdzić zakres dat i datę dodania urządzenia |
| same zera | urządzenie nie zużywało energii albo statystyka jeszcze się nie zebrała | poczekać, sprawdzić obciążenie i aplikację |
| suma godzin różni się od dnia | zaokrąglenia do 0,01 kWh | normalne przy małych wartościach |
| `API_NOT_FOUND` / `ILLEGAL_ACCESS` | akcja niedostępna dla konta OEM albo zmieniło się API | sprawdzić inne akcje, porównać z aplikacją, ewentualnie analizować ruch aplikacji |
| brak modułu `requests` / `Crypto` | brak bibliotek | zainstalować `requests` i `pycryptodome` |

---

## 13. Bezpieczeństwo

- Nie publikować hasła do konta LEDVANCE/Tuya.
- Nie publikować `local_key`.
- `devId` sam w sobie jest mniej wrażliwy niż hasło i `local_key`, ale też lepiej nie wrzucać go bez potrzeby do publicznych repozytoriów.
- Pliki wynikowe `*.txt` z raportami zwykle nie są sekretami, ale pokazują wzorce zużycia energii w domu.
- Jeśli projekt trafi do gita, dodać do `.gitignore` co najmniej pliki z sekretami i logami, np. `.env`, `*.log`, ewentualnie raporty `*.txt`, jeśli nie mają być wersjonowane.

Przykładowe `.gitignore`:

```gitignore
.env
*.log
__pycache__/
dzis.txt
wczoraj.txt
tydzien.txt
miesiac.txt
rok.txt
total.txt
```

---

## 14. Podsumowanie dla kolejnej osoby

Najkrótsza droga do działania:

1. Zostawić z repozytorium tylko katalog `pyscript_modules/tuya/` z plikami `api.py`, `const.py`, `exceptions.py`, `__init__.py`.
2. Dodać własny skrypt, np. `energia_wszystko.py`.
3. Ustawić `DEV_ID` gniazdka.
4. Ustawić zmienne `LEDVANCE_USERNAME` i `LEDVANCE_PASSWORD`.
5. Logować się przez `TuyaAPI(username, password, country_code=48)`.
6. Pobierać statystyki akcjami `tuya.m.dp.stat.*` oraz `tuya.m.dp.rang.stat.*` dla `dpId=17`, `type="sum"`.
7. Traktować wyniki jako kWh, liczyć koszt jako `kWh * cena_za_kWh`.
8. Pamiętać o limicie logowania: jedno logowanie, pauzy między zapytaniami, brak częstych uruchomień.

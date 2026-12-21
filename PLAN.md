# Plan realizacji: monitor zużycia energii (widget KDE Plasma 6)

> Status: w realizacji · ostatnia aktualizacja: 2026-12-21

---

## 0. Podział dokumentacji (żeby niczego nie opisywać dwa razy)

| Plik | Odpowiada na pytanie | Co zawiera |
|---|---|---|
| `README.md` | „Jak uruchomić projekt?” | Opis projektu, struktura, instalacja, szybki start i linki do obu dokumentów |
| `docs/TUYA_API.md` | „Skąd i jak biorę dane?” | Fakty o gniazdku Tuya: DP, akcje API, formaty dat, logowanie, limity, liczenie kosztów, bezpieczeństwo |
| `PLAN.md` (ten plik) | „Co budujemy, w jakiej kolejności i dlaczego?” | Wymagania, architektura, decyzje, etapy, ryzyka, testy |

Zasady:

- Fakty o Tuya żyją **wyłącznie w docs/TUYA_API.md**. Tutaj tylko się do nich odwołuję, np. „TUYA_API.md §9”.
- Decyzje projektowe i zadania żyją **wyłącznie tutaj**.
- Gdy zmieni się zachowanie Tuya albo urządzenia → poprawka w `docs/TUYA_API.md`. Gdy zmieni się plan → poprawka tutaj.
- Wnioski z pracy (np. ustalone jednostki DP w etapie 2) trafiają do `docs/TUYA_API.md`, bo to fakty o urządzeniu.
- **Zmiana nazwy README:** wykonane w etapie 9 — dane Tuya przeniesiono do `docs/TUYA_API.md`, powstał krótki `README.md` projektu i zaktualizowano odwołania w repozytorium.

---

## 1. Cel i wymagania

Aplikacja do monitorowania zużycia energii przez gniazdko LEDVANCE AC28208 (TUYA_API.md §1), działająca jako widget w KDE Plasma 6.

| # | Wymaganie |
|---|---|
| W1 | Działa na **Plasma 6** (wymóg twardy) |
| W2 | Źródłem danych jest gniazdko z pomiarem energii (TUYA_API.md §1) |
| W3 | Dane **na żywo** pobierane co kilka sekund bezpośrednio z gniazdka |
| W4 | Dane **historyczne** pobierane przez internet z API Tuya (TUYA_API.md §5–6) |
| W5 | Ikona obok zegara: wykres słupkowy, najwyższy słupek = największa wartość, dół = 0, słupki jasnozielone |
| W6 | Po kliknięciu: przegląd danych jak w kalendarzu: wybór roku i miesiąca oraz lista dni z kWh i kosztem |
| W7 | Zakładka ustawień, m.in. cena 1 kWh |
| W8 | Nie wolno przekraczać limitu logowań Tuya (TUYA_API.md §9): żadnych logowań przy każdym odświeżeniu |

**Poza zakresem MVP:** taryfy strefowe i historia cen, powiadomienia, wiele gniazdek, Plasma 5.

---

## 2. Założenia do potwierdzenia

Praca może ruszyć na wartościach domyślnych. Zmiana któregokolwiek założenia jest tania, jeśli zrobimy ją wcześnie.

| # | Kwestia | Przyjęte domyślnie | Alternatywa |
|---|---|---|---|
| Z1 | Co pokazują słupki w ikonie | Moc chwilowa (W) z ostatnich odczytów na żywo, domyślnie 12 próbek co 5 s (ustawienie 4–48; ikona w zasobniku ma ok. 22 px) | Zużycie godzinowe z dzisiaj (TUYA_API.md §6, `hour.list`) jako przełącznik w ustawieniach (po MVP) |
| Z2 | Gdzie ikona | Zasobnik systemowy obok zegara; można też umieścić na panelu | Tylko panel |
| Z3 | Cena kWh | Jedna globalna cena stosowana do całej historii | Historia cen / taryfy (po MVP) |
| Z4 | Język interfejsu | Polski | Tłumaczenia (po MVP) |

---

## 3. Architektura

```text
 ┌──────────────┐   LAN, protokół lokalny Tuya   ┌─────────────────────────┐
 │  Gniazdko    │ ◄────────────────────────────► │  Backend (Python)       │
 │  LEDVANCE    │        (TinyTuya, DP 18–20)    │  usługa systemd --user  │
 └──────┬───────┘                                │  • moduł live           │
        │ raportuje przyrosty                    │  • moduł historii       │
        ▼                                        │  • cache SQLite         │
 ┌──────────────┐   HTTPS (TUYA_API.md §5–6)          │  • serwer HTTP          │
 │ Chmura Tuya  │ ◄────────────────────────────► │    127.0.0.1:8787       │
 └──────────────┘                                └────────────┬────────────┘
                                                              │ JSON po HTTP
                                                              │ (tylko localhost)
                                                 ┌────────────▼────────────┐
                                                 │  Widget Plasma 6 (QML)  │
                                                 │  • ikona słupkowa       │
                                                 │  • popup: kalendarz     │
                                                 │  • ustawienia (cena)    │
                                                 └─────────────────────────┘
```

### Podział odpowiedzialności

| Warstwa | Robi | Nie robi |
|---|---|---|
| **Backend** (Python) | Loguje się do Tuya raz, pobiera dane z chmury i z gniazdka, trzyma cache, udostępnia JSON | Nie zna ceny, nie liczy kosztów |
| **Widget** (QML + JS) | Prezentacja, nawigacja, ustawienia, **liczenie kosztów** (kWh × cena) | Nie zna Tuya, nigdy się nie loguje |

### Uzasadnienie kluczowych decyzji

- **Osobny backend**, bo biblioteka z `docs/TUYA_API.md` jest w Pythonie, a widget nie może logować się przy każdym odświeżeniu (TUYA_API.md §9). Jedna długo żyjąca sesja rozwiązuje oba problemy.
- **HTTP na localhost**, bo QML ma wbudowany `XMLHttpRequest`, a odczyt plików z QML jest w Qt 6 domyślnie zablokowany. Rezerwowa opcja: źródło danych `executable` (moduł `plasma5support`) wywołujące skrypt CLI.
- **Cache SQLite** (biblioteka standardowa), bo zakończone miesiące się nie zmieniają, więc pobieramy je raz.
- **Koszt liczony w widgecie**, a w bazie tylko kWh. Zmiana ceny przelicza wszystko natychmiast, bez zapytań do API.
- **Brak dnia ≠ 0 kWh** (TUYA_API.md §7, uwaga o dniach bez danych): API i widget rozróżniają „brak danych” od „zero”.

### Kontrakt API backendu

Wartości energii zawsze w kWh jako liczby, bez kosztów.

| Endpoint | Zwraca | Uwagi |
|---|---|---|
| `GET /health` | Stan: gniazdko online/offline, czas ostatniego odczytu live, czas ostatniej synchronizacji z chmurą, ostatni błąd | Do wskaźnika stanu w widgecie |
| `GET /live?n=24` | Ostatnie `n` próbek: czas, moc (W), napięcie (V), prąd (A) | Z bufora w pamięci |
| `GET /history/month?year=&month=` | Dni (data, kWh), suma, `status`: `ok` / `loading` / `error`, `fetched_at` | Dni bez danych są pominięte, nie zerowane |
| `GET /history/year?year=` | 12 miesięcy (kWh) | Widok roczny, porównania |
| `GET /history/total` | Suma od początku działania urządzenia | Opcjonalne |
| `GET /history/range` | Pierwszy miesiąc z danymi (`first_month`) albo `null`, gdy danych jeszcze nie ma | Do ograniczenia nawigacji po miesiącach w widgecie. Backend ustala go z widoków rocznych (cache), zwykle jednym–dwoma zapytaniami do chmury |

Zasada działania: backend **zawsze odpowiada od razu z cache**. Jeśli danych brakuje, zwraca `loading`, zleca pobranie w tle (kolejka z pauzami, TUYA_API.md §9), a widget dopytuje po chwili.

### Format odpowiedzi (wersja robocza v0)

Wspólne zasady: czas to sekundy Unix (liczba), daty mają postać `YYYY-MM-DD`, energia jest w kWh (liczby zaokrąglone do 0,01 jak w TUYA_API.md §1), a `null` oznacza **brak danych**, nie zero. Odpowiedzi historii mają pole `status`: `ok`, `loading` albo `error` (wtedy dodatkowo `error` z komunikatem). Błędne zapytanie kończy się kodem HTTP 400 lub 404 i treścią `{"error": "..."}`.

Przykładowe odpowiedzi zwraca `tools/mock_backend.py`; prawdziwy serwer (etap 3) ma być z nimi zgodny. Zgodność sprawdzają wspólne walidatory `backend/tests/contract.py`: przechodzą je zarówno atrapa, jak i (docelowo) `server.py`.

```text
GET /health
{"status": "ok", "device_online": true, "last_live_at": 1766241000.0,
 "last_cloud_sync_at": 1766240000.0, "last_error": null}

GET /live?n=24            (próbki od najstarszej do najnowszej)
{"interval_seconds": 5, "samples": [
  {"time": 1766241000.0, "power_w": 312.4, "voltage_v": 230.8, "current_a": 1.354}]}

GET /history/month?year=2026&month=12
{"year": 2026, "month": 12, "status": "ok", "fetched_at": 1766240000.0,
 "days": [{"date": "2026-12-19", "kwh": 3.12}, {"date": "2026-12-20", "kwh": 1.07}],
 "total_kwh": 4.19}

GET /history/year?year=2026    (zawsze 12 miesięcy; null = brak danych)
{"year": 2026, "status": "ok", "fetched_at": 1766240000.0,
 "months": [{"month": 1, "kwh": null}, {"month": 2, "kwh": 61.4}, "..."],
 "total_kwh": 480.2}

GET /history/total
{"status": "ok", "fetched_at": 1766240000.0, "total_kwh": 912.7}

GET /history/range       (od kiedy są dane; first_month = null, gdy danych jeszcze nie ma)
{"status": "ok", "fetched_at": 1766240000.0, "first_month": {"year": 2025, "month": 11}}
```

Gdy `status` = `loading`: `fetched_at` i `total_kwh` mają wartość `null`, a `days` / `months` są puste (w `/history/range` `fetched_at` i `first_month` mają wartość `null`). Miesiąc bez żadnych danych (przed dodaniem urządzenia albo w przyszłości) ma `days` puste i `total_kwh` = `null`.

---

## 4. Struktura repozytorium

```text
projekt-energii/
  README.md                     # opis, instalacja, szybki start
  docs/TUYA_API.md              # dane i API Tuya
  PLAN.md                       # ten plik
  .gitignore                    # sekrety, logi, cache (TUYA_API.md §13)
  backend/
    energy_backend/
      tuya/                     # kopia z pyscript_modules/tuya (TUYA_API.md §2)
      cloud.py                  # historia z chmury + kolejka zapytań
      local.py                  # odczyty na żywo (TinyTuya)
      livebuffer.py             # bufor kołowy ostatnich próbek
      store.py                  # SQLite, reguły świeżości cache
      history.py                # kolejka pobierania i odpowiedzi historii (store + fetcher)
      server.py                 # HTTP na 127.0.0.1
      config.py                 # wczytywanie konfiguracji i sekretów
      main.py
    tests/                      # smoke, config, livebuffer, store, history, cloud, mock_backend, contract (+ fake_tuya.py)
    requirements.txt
    requirements-dev.txt        # pytest
    pytest.ini
    config.example.toml         # wzór dla ~/.config/energy-monitor/config.toml
  widget/
    org.example.energymonitor/  # identyfikator widgetu do ustalenia
      metadata.json
      contents/
        ui/                     # main.qml, widoki, wykres, lista dni, strona ustawień
        code/                   # history.js: nawigacja, wiersze dni, koszty (testowane bez Plasmy)
        config/                 # schemat konfiguracji i definicja zakładek
    tests/                      # testy komponentów QML bez ekranu (PySide6)
    requirements-dev.txt        # PySide6-Essentials, pytest (opcjonalne)
  systemd/
    energy-backend.service
  tools/
    mock_backend.py             # atrapa backendu do pracy nad widgetem
    energia_wszystko.py         # istniejące skrypty (TUYA_API.md §8): wzorzec do porównań
    print-local-keys.py
  scripts/
    dev.sh                      # pomocnik: setup, test, mock, check-config, widget-*
    install.sh                  # instalator, etap 9
```

---

## 5. Etapy realizacji

Rozmiar: **S** (krótki), **M** (średni), **L** (duży). Każdy etap kończy się sprawdzalnym kryterium „Gotowe gdy”.

### Etap 0: Środowisko i dane wejściowe (S)

- [x] Sprawdzić `plasmashell --version` (wymagane 6.x — `plasmashell 6.7.5`)
- [x] Sprawdzić, że działają polecenia `kpackagetool6` i `plasmoidviewer` (pakiet `plasma-sdk`) (`kpackagetool6` jest w `/usr/bin/kpackagetool6`; `plasmoidviewer` brak, opcjonalny)
- [x] Założyć repozytorium wg §4 i `.gitignore` (TUYA_API.md §13)
- [x] Utworzyć wirtualne środowisko Python; zainstalować `requests`, `pycryptodome` (TUYA_API.md §3) oraz `tinytuya` (skrót: `scripts/dev.sh setup`)
- [ ] Zdobyć `devId` i `local_key` (TUYA_API.md §10); ustawić kod kraju 48 i strefę czasową (TUYA_API.md §4)
- [ ] Zarezerwować stały adres IP gniazdka w routerze

**Gotowe gdy:** przykład z TUYA_API.md §11 zwraca sumę całkowitą dla Twojego gniazdka.

### Etap 1: Backend, historia z chmury (M)

- [x] Przenieść moduł `tuya` do `backend/` (TUYA_API.md §2), zastosować poprawki z TUYA_API.md §4 (skopiowane z `ha-ledvance-tuya-resync-localkey/pyscript_modules/tuya/` wraz z `LICENSE`; ma już importy względne i `Europe/Warsaw`, dodatkowo `_handle()` w `api.py` zachowuje `errorCode` i `errorMsg`, żeby `cloud.py` rozpoznawał limity zapytań i błędy API)
- [x] Moduł `cloud`: jedna sesja na cały czas życia procesu; pobieranie dni miesiąca, miesięcy roku i sumy całkowitej (akcje: TUYA_API.md §6): `cloud.py`. Przetestowany na atrapie `TuyaAPI` (`tests/fake_tuya.py`); **jeszcze nie z prawdziwą chmurą**, bo wymaga modułu `tuya` i Twojego konta
- [x] Kolejka zapytań z pauzą 2 s; po błędzie limitu odczekać co najmniej minutę (TUYA_API.md §9, §12): `history.py` (`HistoryService`), przetestowana na atrapie fetchera; zapytanie odrzucone przez limit wraca do kolejki samo, a po zwykłym błędzie kolejna próba następuje najwcześniej po 60 s
- [x] Schemat SQLite: dni (data, kWh), znaczniki pobrania miesięcy i lat, sumy miesięczne, suma całkowita: `store.py`
- [x] Reguły świeżości: bieżący okres odświeżany co 30–60 min; okres uznany za finalny dopiero, gdy pobranie nastąpiło co najmniej `final_margin` po jego końcu (domyślnie doba zapasu na spóźnione dane z chmury; wartość do potwierdzenia doświadczalnie), bo inaczej ostatni dzień mógłby zostać niepełny
- [x] Rozróżnienie „brak dnia” i „0 kWh” już na poziomie bazy
- [x] CLI diagnostyczne: `scripts/dev.sh probe-cloud` (`python -m energy_backend.cloud probe`) pobiera sumę, bieżący miesiąc i rok i pokazuje surowe odpowiedzi oraz wyniki
- [x] Testy na atrapie API Tuya
- [x] Zweryfikować na prawdziwym koncie założenia z nagłówka `cloud.py` (znaczenie pola `min` w odpowiedzi o miesiące, klucze `days` i `values` przy pustym zakresie, forma błędów) poleceniem `scripts/dev.sh probe-cloud`; wynik dopisać do TUYA_API.md §6 (`min: '202612'` potwierdzone jako pierwszy miesiąc z danymi; wcześniejsze miesiące w `result` mają `'0'`, a `days`/`values` zwracają tylko dni z danymi)

**Gotowe gdy:** `probe-cloud` pokazuje dane zgodne z aplikacją LEDVANCE i z `energia_wszystko.py`, a backend przy drugim zapytaniu o ten sam miesiąc bierze dane z cache bez ponownego logowania.

### Etap 2: Backend, odczyty na żywo (M)

- [x] Moduł `local` na TinyTuya: stałe połączenie, odczyt prądu, mocy i napięcia co ok. 5 s (DP 18/19/20, TUYA_API.md §1). Kod przetestowany na atrapie urządzenia; **nie sprawdzony jeszcze na prawdziwym gniazdku**
- [x] Ustalić na urządzeniu skale jednostek (potwierdzone `probe-local` 2026-12-21: prąd w mA `/ 1000`, moc w `0,1 W` `/ 10`, napięcie w `0,1 V` `/ 10`; **dopisać wynik do TUYA_API.md §1** — dopisane). Dodatkowo wykryto częściowe pakiety DP (bez DP 20 przy zmianie mocy/prądu), obsłużone w `LocalPoller`
- [x] Bufor kołowy w pamięci (np. ostatnie 15 min): `livebuffer.py`
- [x] Ponowne łączenie z wydłużanym odstępem (backoff), wykrywanie offline (własne ponawianie TinyTuya wyłączone, bo blokowało odczyt na ok. 20 s przy nieosiągalnym gniazdku)
- [ ] Sprawdzić, jak gniazdko zachowuje się przy równoległej pracy aplikacji LEDVANCE SMART+ (urządzenia Tuya często ograniczają liczbę połączeń lokalnych)

**Gotowe gdy:** proces wypisuje moc co 5 s i po odłączeniu/podłączeniu gniazdka sam wraca do działania.

### Etap 3: Backend, serwer HTTP i usługa (M)

- [x] Serwer HTTP (biblioteka standardowa, wątki) tylko na `127.0.0.1`, endpointy z §3, z kontrolą nagłówka Host. Źródło historii podłącza się przez `HistoryProvider`; `main.py` składa odczyty na żywo, historię z chmury (`HistoryService` + `CloudFetcher`, cache w `~/.local/share/energy-monitor/history.sqlite3`) i serwer. Bez modułu `tuya` historia zwraca czytelny błąd z instrukcją
- [x] Konfiguracja w `~/.config/energy-monitor/config.toml` (devId, IP, local_key, login, port, interwały), prawa dostępu 600: `config.py`, sprawdzenie: `python -m energy_backend.config check`
- [x] Hasło w `keyring` (Secret Service, obsługiwany przez KWallet); awaryjnie zmienne środowiskowe jak w TUYA_API.md §4 (kod gotowy i przetestowany na atrapie keyring; sprawdzić z prawdziwym KWallet, zapis: `python -m energy_backend.config set-password`)
- [ ] Jednostka `systemd --user`: autostart, restart po awarii, logi w journald
- [x] `tools/mock_backend.py` serwujący przykładowe dane, żeby pracować nad widgetem bez Tuya i bez limitów

**Gotowe gdy:** `curl 127.0.0.1:8787/live` zwraca dane, a po restarcie komputera usługa działa sama.

### Etap 4: Widget, szkielet (S)

- [x] Paczka widgetu: `metadata.json` dla Plasma 6 (minimalna wersja API 6.0), `main.qml` (napisana na wzór widgetów z kodu KDE; **jeszcze nieuruchomiona w Plasmie**)
- [x] Oznaczenie widgetu jako dostępnego w zasobniku: klucz `X-Plasma-NotificationAreaCategory` (wartość `Hardware`). Sprawdzone na metadanych widgetu „Disks & Devices” z Plasma 6 (lustro KDE na GitHubie); klucza `X-Plasma-NotificationArea`, który wpisałem wcześniej z pamięci, tam nie ma
- [x] Instalacja przez `kpackagetool6`, test na prawdziwym panelu Plasma 6.7.5 (atrapa `mock_backend.py`: wykres, popup, historia i koszty działają)
- [x] Warstwa danych w QML: klient HTTP, timer odpytujący `/live` co 5 s, obsługa braku backendu (w `main.qml`)

**Gotowe gdy:** widget jest widoczny w zasobniku obok zegara i pokazuje ostatnią moc z atrapy backendu.

### Etap 5: Widget, ikona słupkowa (M)

- [x] Komponent wykresu `BarChart.qml`: N słupków (domyślnie 12); wysokość = wartość / maksimum z widocznego okna, zero na dole; jasnozielony kolor zdefiniowany w jednym miejscu. Przetestowany bez ekranu: `scripts/dev.sh widget-test`
- [x] Skalowanie do wysokości i orientacji panelu (poziomy/pionowy) (`CompactRepresentation.qml`; do wizualnego sprawdzenia w Plasmie)
- [x] Stany skrajne: brak danych (puste słupki), same zera (bez dzielenia przez zero), backend offline (ikona przygaszona)
- [x] Tooltip: aktualna moc (W), status gniazdka offline oraz dzisiejsze zużycie (kWh i koszt) z bieżącego miesiąca historii

**Gotowe gdy:** ikona jest czytelna na panelach o różnej wysokości i w jasnym oraz ciemnym motywie.

### Etap 6: Widget, popup z historią (L)

- [x] Logika widoku w JS (`contents/code/history.js`): nawigacja po miesiącach i latach z limitami, wiersze dni (brak danych ≠ 0), koszty kWh × cena, podsumowania, wiersze widoku rocznego, formatowanie po polsku. Przetestowana bez Plasmy (`scripts/dev.sh widget-test`)
- [x] Nagłówek: przełączanie roku i miesiąca (oraz przejście między widokiem miesiąca i roku w `FullRepresentation.qml`)
- [x] Lista dni: data, kWh (przy małych wartościach także Wh), koszt w PLN, proporcjonalny pasek względem maksimum miesiąca
- [x] Podsumowanie miesiąca: suma kWh, koszt, średnia dzienna (TUYA_API.md §7), liczba brakujących dni
- [x] Wybór miesiąca z listy 12 miesięcy z sumami (`/history/year`)
- [x] Stany: ładowanie (`loading` z automatycznym ponawianiem), dzień bez danych, błąd z przyciskiem ponowienia, miesiące przyszłe zablokowane
- [x] Endpoint `GET /history/range` (pierwszy miesiąc z danymi): `HistoryService.data_range()`, atrapa, walidator kontraktu; `main.qml` pobiera go przy starcie i przy otwarciu okna, a okno pokazuje „Dane od: …”
- [x] Zakres dat ograniczony do okresu, w którym urządzenie było na koncie: nawigacja używa `canShiftMonth` z `firstMonth` jako dolną granicą i bieżącego miesiąca jako górną

**Gotowe gdy:** można przejść przez wszystkie miesiące i dni, a wartości zgadzają się z `energia_wszystko.py` (TUYA_API.md §8).

### Etap 7: Widget, ustawienia (S)

- [x] Schemat konfiguracji i strona ustawień w standardowym oknie konfiguracji widgetu Plasmy (`main.xml`, `config.qml`, `configGeneral.qml`; jeszcze nieuruchomione w Plasmie)
- [x] Opcje MVP: cena za kWh (domyślnie 1,30 PLN jak w przykładach TUYA_API.md §8), adres backendu (jeden URL), interwał odświeżania, liczba słupków, symbol waluty
- [x] Zmiana ceny przelicza listę od razu, bez zapytań do backendu (reaktywne wiązania w `FullRepresentation.qml` i tooltipie `main.qml`; wymaga potwierdzenia w Plasmie)

**Gotowe gdy:** zmiana ceny natychmiast zmienia koszty w liście i przetrwa restart Plasmy.

### Etap 8: Odporność i szlify (M)

- [ ] Zachowanie przy: braku internetu, wyłączonym backendzie, limicie Tuya, wygasłej sesji, zmienionym haśle
- [x] Czytelne komunikaty w popupie i wskaźnik stanu z `/health` (`main.qml` odpytuje `/health`, `FullRepresentation.qml` pokazuje stan gniazdka, czasy ostatnich odczytów live/chmura i ostatni błąd)
- [ ] Pomiar zużycia CPU/RAM backendu i widgetu w ciągu kilku godzin
- [ ] Test po restarcie, uśpieniu i wznowieniu komputera oraz zmianie sieci
- [x] Testy automatyczne backendu: cache, reguły świeżości, parser odpowiedzi API (`test_store.py`, `test_cloud.py`, `test_history.py`, `test_tuya_api.py`, `test_contract.py` — do uruchomienia przez `scripts/dev.sh test`)

**Gotowe gdy:** 24 godziny pracy bez ręcznej interwencji i bez błędu limitu zapytań.

### Etap 9: Pakowanie i dokumentacja (S)

- [x] `scripts/install.sh`: środowisko Python, jednostka systemd (z rzeczywistymi ścieżkami repozytorium), instalacja widgetu, wzór `config.toml` (`chmod 600`)
- [x] Ikona widgetu, opis i wersja w metadanych (`contents/icons/org.example.energymonitor.svg`, `metadata.json` v0.2.0)
- [x] Reorganizacja dokumentacji (§0): `README.md` → `docs/TUYA_API.md`, nowy krótki `README.md`, aktualizacja odwołań w repozytorium
- [x] Opcjonalnie paczka `.plasmoid` (`scripts/dev.sh widget-pack`)

**Gotowe gdy:** instalacja od zera na czystym koncie użytkownika działa jednym skryptem.

### Po MVP: pomysły (część z TUYA_API.md §7)

- Porównanie miesięcy, prognoza kosztu miesiąca
- Przełącznik źródła słupków: godziny z dzisiaj (TUYA_API.md §6)
- Historia cen i taryfy strefowe
- Powiadomienie po przekroczeniu zadanej mocy
- Całkowanie mocy na żywo (W × czas) dla dokładniejszych sum dziennych niż krok 10 Wh
- Obsługa wielu gniazdek

---

## 6. Ryzyka

| Ryzyko | Skutek | Zapobieganie |
|---|---|---|
| Nieoficjalne API Tuya się zmieni (TUYA_API.md, wstęp i §12) | Historia przestaje się pobierać | Cała obsługa chmury w jednym module `cloud`, testy na atrapie, widget pokazuje dane z cache z informacją o ich wieku |
| Limit logowań (TUYA_API.md §9) | Błąd `REQUEST_TOO_FREQUENTLY...` | Jedna sesja, kolejka z pauzami, backoff; widget nigdy nie loguje |
| Zaokrąglenia do 10 Wh (TUYA_API.md §1) | Dni z małym poborem pokazują 0,00 kWh | Pokazywać też Wh; po MVP całkowanie mocy na żywo |
| Komunikacja lokalna: zmiana IP, nowy `local_key` po ponownym parowaniu, limit połączeń | Brak danych na żywo | Rezerwacja IP, wyraźny status offline, procedura odświeżenia klucza (TUYA_API.md §10) |
| Różnice API Plasma 5 i 6 | Widget nie działa lub działa częściowo | Celować wyłącznie w Plasmę 6, nie opierać się na starszych poradnikach, izolować zależności od API w małych komponentach |
| Wyciek sekretów (TUYA_API.md §13) | Dostęp do konta lub gniazdka | `keyring`, prawa 600, `.gitignore`, serwer tylko na localhost |
| Jedna globalna cena (Z3) | Zmiana ceny przelicza całą historię wstecz | Świadoma decyzja na MVP; historia cen po MVP |
| Widget powstał bez dostępu do Plasmy (bez ekranu przetestowany tylko wykres) | Błędy wyjdą dopiero po instalacji | Pierwsze uruchomienie w `plasmoidviewer` na atrapie backendu; przy błędach wkleić komunikaty z konsoli, poprawimy od razu |

---

## 7. Strategia testów

- **Backend:** testy jednostkowe na atrapie API Tuya i na atrapie urządzenia lokalnego; osobne testy reguł cache.
- **Widget:** rozwój na `mock_backend.py`; ręczna lista kontrolna: ikona w zasobniku i na panelu, motyw jasny i ciemny, panel poziomy i pionowy, backend wyłączony. Sam wykres ma testy automatyczne bez ekranu (`widget/tests/`, `scripts/dev.sh widget-test`).
- **Zgodność danych:** dni, miesiące i suma w widgecie mają się zgadzać z wynikiem `energia_wszystko.py` (TUYA_API.md §8) dla tego samego okresu.
- **Odporność:** odcięcie internetu, zatrzymanie usługi, zmiana ceny w trakcie pracy.

---

## 8. Definicja ukończenia MVP

- [ ] W1: widget działa na Plasma 6
- [ ] W3: ikona obok zegara odświeża się co kilka sekund danymi z gniazdka
- [ ] W5: słupki jasnozielone, skala od 0 do maksimum
- [ ] W4 i W6: popup pokazuje każdy miesiąc z historii z kWh i kosztem dla każdego dnia
- [ ] W7: ustawienia z ceną kWh, zmiana działa od razu
- [ ] W8: 24 godziny pracy bez błędu limitu zapytań Tuya
- [ ] Instalacja od zera jednym skryptem

# Książka kodowa – wpisy polskich europosłów na X (wersja v1.1, pilotaż)

Cel: zmierzyć **stosunek do UE** (w tym dyskurs wokół polexitu), **ramy interpretacyjne**, **przypisywanie winy** i **sentyment wobec UE i Rosji** we wpisach polskich europosłów X kadencji (od 16.07.2024).
Wersja: `v1.1` (pilotaż). Nowość względem v1.0: wymiar 4 **kierunek integracji** (rozdz. 3b), zawężenie ramy `suwerennosc`, oraz **propozycje doprecyzowań oznaczone „proponowane, do zatwierdzenia”** (rozdz. 10 – nie są jeszcze obowiązujące; do czasu zatwierdzenia kodujemy według reguł z rozdz. 0–9). Historia zmian: rozdz. 9.

## 0. Zasady ogólne
1. **Jednostka kodowania: wpis.** Kodujemy **własny tekst europosła** (`text`). Tekst cytowanego/komentowanego wpisu (`referenced_text`) służy wyłącznie jako **kontekst** – nie kodujemy jego treści, chyba że wpis jest czystym retweetem.
2. **Czysty retweet (RT)**: kodujemy treść retweetowanego tekstu, ale oznaczamy `rt=1`. Retweet traktujemy jako *aprobatę* treści (słabszy sygnał niż wpis własny – analizy podawaj osobno z RT i bez).
3. **Cytat / odpowiedź z własnym komentarzem**: kodujemy komentarz europosła. Jeśli komentarz jest pusty/ucięty albo bez sensu bez kontekstu (np. „Dokładnie!”), użyj kontekstu, by ustalić, z czym europoseł się zgadza, i obniż pewność (`confidence`).
4. **Kodujemy to, co powiedziano, nie to, co sądzimy o autorze.** Nie uwzględniamy wiedzy o partii europosła, żeby rozstrzygać wątpliwe przypadki (partia służy do analiz, nie do kodowania).
5. **Ironia i sarkazm**: koduj intencję, jeśli jest jednoznaczna z tekstu (np. „Dzięki, Bruksello, za kolejny genialny pomysł” = krytyka). Jeśli wątpliwa → niższa `confidence`.
6. **Jedna etykieta główna** (wymiary 1, 3, sentyment) – wybierz najbardziej dominującą. **Wielokrotne etykiety** tylko tam, gdzie zapisano (ramy – maks. 2; wina – wiele).
7. **Zakres wymiarów**: wymiar 1 (stosunek do UE) – tylko wpisy, w których UE/integracja/polityka UE jest *przedmiotem* wypowiedzi (typowo tematy ue, polexit, euro, zielony_lad, ets). W pozostałych: `nie dotyczy`. Samo wspomnienie „w UE” jako tło ≠ stosunek do UE.
8. **Pewność** `confidence`: 3 = jednoznaczne; 2 = rozsądna interpretacja, możliwa alternatywa; 1 = zgadywanie / brak kontekstu / ironia. Do każdego wpisu **jedno zdanie uzasadnienia** (`uzasadnienie`).
9. Język wpisów: polski (czasem angielski). Kodujemy po polsku niezależnie od języka wpisu.

## 1. Wymiar 1 – Stosunek do UE (`stance`)
Tylko gdy UE (instytucje, polityki, integracja, członkostwo) jest przedmiotem wypowiedzi. Rozróżnienie *twardy/miękki* wg Taggart & Szczerbiak.

| Kod | Definicja | Wskazówki |
|---|---|---|
| `euroentuzjazm` | Wyraźne poparcie dla UE/integracji i/lub jej pogłębienia; UE jako rozwiązanie, wartość, źródło korzyści. | „UE to nasza siła”, wezwanie do większej integracji (np. wspólna obrona), obrona UE przed krytyką, chwalenie decyzji UE bez zastrzeżeń. |
| `europragmatyzm` | Akceptacja członkostwa/UE połączona z oceną instrumentalną: korzyści i koszty; krytyka konkretnych rozwiązań **lub** obrona interesu Polski *w ramach* UE bez kwestionowania członkostwa. | „Dobrze, że dostaliśmy środki z KPO, ale reguły trzeba zmienić”; „Polska wynegocjowała wyjątek”. |
| `eurosceptycyzm miękki` | Krytyka konkretnych polityk, instytucji lub kierunku integracji (nie zasady członkostwa) o wyraźnie wrogim/odrzucającym tonie; sprzeciw wobec dalszej integracji; „Polska musi się bronić przed Brukselą”. | „Pakt migracyjny to dyktat Brukseli”, „Zielony Ład zniszczy rolnictwo”, „Bruksela odbiera nam suwerenność”, bez postulatu wyjścia. |
| `eurosceptycyzm twardy` | Kwestionowanie członkostwa Polski w UE lub samej legitymizacji UE: postulat wyjścia, opis UE jako z natury wrogiej/zbędnej/okupacyjnej, pochwała polexitu, „UE do likwidacji”. | „Czas na Polexit”, „Wyjdźmy z tej Unii”, „UE to nowy ZSRR, trzeba z niej wyjść”. Samo ostrzeganie, że ktoś *chce* wyprowadzić Polskę (bez poparcia) → nie twardy (patrz dyskurs polexit). |
| `neutralny-informacyjny` | UE jako przedmiot, ale informacja/relacja bez oceny (komunikaty, harmonogramy, głosowania, „dziś w PE przyjęto…”). | Brak słów wartościujących; sam fakt. Zapowiedź własnego wystąpienia bez oceny. |
| `nie dotyczy` | UE tylko w tle lub w ogóle nie jest przedmiotem. | „Rozmawiałem w Brukseli z …” (miejsce), spór krajowy. |

Reguły:
- **R1 (miękki vs twardy)**: twardy tylko przy kwestionowaniu *członkostwa/istnienia* UE. Ostry język bez tego → miękki.
- **R2 (pragmatyzm vs miękki)**: jeśli dominuje ton odrzucenia/wrogości wobec UE (UE jako przeciwnik) → miękki; jeśli ton „załatwmy to lepiej w ramach UE” → pragmatyzm.
- **R3 (atak na krajowego przeciwnika)**: atak na rząd/partię za *antyunijność* lub obrona UE przed krajową krytyką = `euroentuzjazm`/`europragmatyzm` (patrz sentyment: pozytywny wobec UE). Atak na rząd za to, że „ugina się przed Brukselą” = eurosceptycyzm miękki (krytyka UE jest tu przesłanką).
- **R4 (obrona kontra atak)**: w wątpliwych przypadkach pytaj: *co autor chce, żeby czytelnik pomyślał o UE?*
- **R5**: neutralna informacja z drobnym wartościowaniem (np. „Wreszcie!”) → koduj kierunek wartościowania, `confidence` 2.

### 1b. Cel krytyki (`target`) – typologia Vasilopoulou
Tylko gdy stance ∈ {europragmatyzm (jeśli jest krytyka), eurosceptycyzm miękki, eurosceptycyzm twardy}. W pozostałych: `brak`.
- `zasada` – krytyka *zasady* integracji/członkostwa/ponadnarodowej władzy („UE nie powinna decydować o…”, „UE jako projekt jest zła”).
- `praktyka` – krytyka *obecnego funkcjonowania* i konkretnych polityk/decyzji (pakt migracyjny, ETS2, Zielony Ład, biurokracja, brak reakcji).
- `przyszlosc` – krytyka *kierunku rozwoju* UE / planów pogłębiania integracji (federalizacja, zmiany traktatów, głosowanie większościowe).
- `brak` – brak krytyki.
Reguła: gdy kilka, wybierz tę, która jest *uzasadnieniem* całego wpisu; przy remisie zasada > przyszłość > praktyka.

## 2. Wymiar 2 – Ramy (`frames`, wielokrotne, maks. 2)
Co jest *główną perspektywą* argumentu (nie temat). Wybierz 1, najwyżej 2 najsilniejsze.
- `suwerennosc` – suwerenność i demokracja: kompetencje państwa vs UE, deficyt demokratyczny, veto, referendum, wola narodu. **Od v1.1: tylko gdy wpis wprost odnosi się do oddawania lub zachowania kompetencji** (przenoszenie kompetencji do UE, nowe traktaty, ochrona kompetencji krajowych, prawo veta jako obrona kompetencji, referendum o członkostwie). Samo „dyktat Brukseli”, „UE narzuca” albo ocena skutków polityki bez odniesienia do kompetencji → rama zgodna z argumentem (np. `ekonomia`, `tozsamosc`, `inna`). Rama opisuje *uzasadnienie* stanowiska, a stanowisko wobec kierunku integracji koduje wymiar 4 (rozdz. 3b).
- `tozsamosc` – tożsamość i wartości: kultura, religia, rodzina, naród, „wartości europejskie”, migracje jako zagrożenie/obowiązek moralny.
- `ekonomia` – ekonomia i interes: pieniądze, KPO, koszty, ceny, rolnictwo, konkurencyjność, rynek, podatki, energia (koszty).
- `bezpieczenstwo` – bezpieczeństwo i geopolityka: Rosja, wojna, obrona, NATO, USA, Chiny, granica, energetyka jako bezpieczeństwo.
- `praworzadnosc` – praworządność i instytucje: sądy, KRS, procedury, rozliczenia, odpowiedzialność instytucji, korupcja, standard demokracji (jako zasada prawa, nie „dyktat”).
- `niemcy` – dominacja Niemiec: UE jako narzędzie Niemiec / Berlina, niemiecki interes, „IV Rzesza”, reparacje.
- `inna` – inne ramy (np. klimat jako cel sam w sobie, prawa człowieka, technologia).
- `brak` – brak argumentu/ramy (pozdrowienia, zapowiedzi, czysta relacja).
Reguły: ramy dotyczą *argumentu*, a nie obecności słów: „Niemcy” jako państwo w kontekście bezpieczeństwa ≠ rama `niemcy`. Wpis o Rosji i wojnie → zwykle `bezpieczenstwo`.

## 3. Wymiar 3 – Funkcja w dyskursie polexitu (`polexit_fn`)
Tylko wpisy z tematem polexit (lub wprost o opuszczeniu UE przez Polskę). W pozostałych puste.
- `oskarzenie` – ktoś (partia, rząd, przeciwnik) oskarżany o chęć wyprowadzenia Polski z UE / „polexit” jako argument przeciw przeciwnikowi („PiS/Konfederacja prowadzi do Polexitu”).
- `odparcie` – autor odpiera takie oskarżenie, zaprzecza („Nikt nie chce polexitu”, „to straszenie polexitem”).
- `postulat` – autor wprost postuluje/popiera wyjście Polski z UE lub referendum w tej sprawie.
- `scenariusz` – ostrzeżenie/scenariusz (hipotetyczne skutki wyjścia, „kolejny krok i Polexit”), bez wskazania winnego i bez postulatu.
- `inne` – pozostałe (komentarz akademicki, sondaż, relacja).
Reguła: oskarżenie i odparcie to *funkcje retoryczne*; gdy wpis jednocześnie odpiera i oskarża (np. „To nie my, to oni dążą do polexitu”) → `odparcie` + uwaga w uzasadnieniu (wybierz funkcję dominującą).

## 3b. Wymiar 4 (nowy w v1.1) – Kierunek integracji (`kierunek`)
**Definicja.** Zapisuje, **jaki kierunek integracji europejskiej popiera autor wpisu** – popiera wprost (wartościowanie *pozytywne*: „potrzebujemy wspólnej obrony”) albo przez odrzucenie kierunku przeciwnego (wartościowanie *negatywne*: „nie dla przenoszenia kompetencji do Brukseli”). Zmienna jest **niezależna od ramy**: rama (wymiar 2) jest *uzasadnieniem* stanowiska (ekonomia, bezpieczeństwo, tożsamość…), a `kierunek` mówi, *dokąd* autor chce zmierzać. Jedno stanowisko może być uzasadnione różnymi ramami i odwrotnie.

| Kod | Wartość | Definicja | Typowe sygnały |
|---|---|---|---|
| `poglebianie` | pogłębianie | Poparcie dla przenoszenia kompetencji/instrumentów na poziom UE lub dla ściślejszej współpracy: wspólna obrona, wspólne zadłużenie i instrumenty (np. SAFE), strategiczna autonomia, wejście do strefy euro/Schengen, unijna legislacja w nowych obszarach. | „więcej Europy”, „wspólna armia”, „przystąpienie do strefy euro”, „krok do integracji”. |
| `status_quo` | status quo | Obrona obecnego kształtu członkostwa i podziału kompetencji **lub** zmiany *wewnątrz* istniejących ram (rewizja/reforma ETS, negocjowanie wyjątków), a także **sprzeciw wobec dalszego przenoszenia kompetencji bez żądania ich zwrotu**; obrona członkostwa przed polexitem. | „zmieniamy od środka”, „nie wychodzimy”, „nie zgodzę się na nowe traktaty”, „rewizja ETS”. |
| `oslabianie` | osłabianie (renacjonalizacja kompetencji) | Postulat zmniejszenia zakresu władzy UE: zwrot kompetencji państwom, likwidacja/odrzucenie unijnej polityki lub regulacji jako całości, wyjście z unijnego systemu (np. ETS), opt-out; skrajnie – wyjście z UE (towarzyszy `eurosceptycyzm_twardy`/`postulat`). | „stop Zielonemu Ładowi”, „zlikwidować ETS”, „wyjście z ETS”, „oddać kompetencje państwom”. |
| `rozszerzenie` | rozszerzenie UE | Poparcie dla przyjęcia/związania z UE nowych państw (członkostwo, stowarzyszenie, integracja rynku), np. Ukraina, Mołdawia, Bałkany, Islandia. | „droga do członkostwa”, „referendum akcesyjne – argumenty za”. |
| `nie_dotyczy` | nie dotyczy | Wpis nie wyraża kierunku integracji: krytyka lub pochwała konkretnej decyzji bez żądania zmiany zakresu władzy UE; spór krajowy; informacje; Rosja/wojna bez odniesienia do roli UE. **Temat ≠ kierunek** – sama informacja o procesie integracji bez wartościowania (np. zapowiedź debaty o raporcie o Ukrainie) → `nie_dotyczy`. | |

**Reguły.**
- **K1 (jedna wartość)**: wybierz kierunek, który autor *wprost popiera*; brak jednoznacznego sygnału → `nie_dotyczy` (pewność 2), przy słabym sygnale – wartość z pewnością 1.
- **K2 (granica osłabianie / status quo)**: `oslabianie` tylko przy postulacie *likwidacji, odrzucenia, zwrotu kompetencji lub wyjścia*. Krytyka skutków („ETS2 podniesie ceny”) bez takiego postulatu → `nie_dotyczy`; postulat zmiany treści polityki w ramach UE („zreformować ETS”) → `status_quo`.
- **K3 (sprzeciw wobec pogłębiania)**: „Nie dla wspólnego długu / nowych kompetencji UE” bez żądania cofnięcia → `status_quo`, nie `oslabianie`.
- **K4 (polexit)**: obrona członkostwa przed polexitem (odparcie, oskarżenie o polexit, kontrargument, scenariusz-ostrzeżenie) → `status_quo`. Postulat wyjścia → `oslabianie`.
- **K5 (strefa euro)**: poparcie dla wejścia *dowolnego* państwa do strefy euro = `poglebianie` (nie `rozszerzenie` – rozszerzenie dotyczy członkostwa w UE). Sprzeciw wobec wejścia Polski do strefy euro bez innych postulatów = `status_quo`.
- **K6 (polemika krajowa)**: atak na krajowego przeciwnika bez wyraźnej wypowiedzi o kierunku integracji → `nie_dotyczy` (chyba że zarzut dotyczy samego polexitu – K4).
- **K7 (RT)**: jak w rozdz. 0 – kodujemy treść retweetowanego tekstu (pewność ≤ 2).

**Przykład opracowany.** Wpis: *„Parlament Europejski ZA przystąpieniem Bułgarii do strefy euro. Dla Bułgarii historyczna chwila – cieszy się z przyjęcia wspólnej waluty!”* → `frames = ekonomia` (lub `bezpieczenstwo`/`tozsamosc`, jeśli taki jest argument w tekście – **nie** `suwerennosc`, bo nie ma mowy o oddawaniu/zachowaniu kompetencji), `stance = euroentuzjazm`, `target = brak`, `sent_ue = pozytywny`, **`kierunek = poglebianie`** (przystąpienie kolejnego państwa do strefy euro = pogłębianie integracji; nie `rozszerzenie`, bo nie chodzi o członkostwo w UE).

**Relacja do celu krytyki „przyszłość” (Vasilopoulou, rozdz. 1b).** `target = przyszlosc` oznacza krytykę *kierunku rozwoju* UE (planów pogłębiania) i występuje **tylko wtedy, gdy autor krytykuje** (stance sceptyczny/pragmatyczny z krytyką). `kierunek` jest szerszy: koduje stanowisko autora także wtedy, gdy nikogo nie krytykuje (np. entuzjasta z `target = brak` + `poglebianie`). Zależność jest więc jednokierunkowa: **`przyszlosc` ⇒ `kierunek ∈ {status_quo, oslabianie}`** (autor odrzuca planowane pogłębianie), natomiast `kierunek = poglebianie` ⇒ `target ≠ przyszlosc`. `target = praktyka` lub `zasada` mogą współwystępować z dowolnym kierunkiem (np. `praktyka` + `poglebianie`: „UE powinna szybciej budować wspólną obronę”). Para (`target`, `kierunek`) pozwala odróżnić eurosceptyka „przyszłościowego” (przeciw pogłębianiu, `status_quo`) od „renacjonalizacyjnego” (`oslabianie`) – różnica ważna dla badań nad polexitem. Kontrola spójności: zob. `pilot_stats.md` (tabela `target` × `kierunek`).

## 4. Przypisanie winy (`blame`, wielokrotne)
Kogo autor wskazuje jako *sprawcę problemu/odpowiedzialnego za negatywny stan*. Koduj tylko wprost wskazane podmioty (nie domysły).
`Bruksela-instytucje UE` · `Niemcy` · `rząd Tuska-KO` · `PiS` · `Konfederacja` · `Rosja` · `inna` · `brak` (brak wskazanej winy – wpis nie atakuje/nie obwinia).
Kody w CSV: `bruksela|niemcy|tusk_ko|pis|konfederacja|rosja|inna|brak` rozdzielone `;`.
Reguły: „Bruksela” (KE, PE, instytucje UE) = `bruksela`; „UE” jako ogólny sprawca też `bruksela`. Obwinianie Tuska/koalicji rządzącej = `tusk_ko` (także gdy chodzi o wykonywanie unijnych przepisów – wtedy dodaj `bruksela`, jeśli wprost obwinione). Rosja = `rosja` (Putin, Kreml, rosyjskie władze). Obwinianie Zełenskiego/Ukrainy, Zachodu, USA, mediów, lewicy – `inna`.

## 5. Sentyment zależny od celu (`sent_ue`, `sent_rosja`)
Osobno wobec **UE** (instytucje, polityki, integracja, Bruksela) i **Rosji** (państwo, władza, Putin, polityka, wojna). Tylko jeśli cel jest obecny w wpisie – inaczej puste.
Wartości: `pozytywny` · `negatywny` · `neutralny` · `mieszany` (wyraźnie pozytywne i negatywne oceny tego samego celu).
**Reguła kluczowa: sentyment dotyczy CELU, nie ogólnego tonu wpisu.**
- Atak na PiS/Konfederację za antyunijność („Konfederacja chce wyprowadzić Polskę z UE, to szaleństwo”) → `sent_ue = pozytywny` (broni UE), ton ogólny negatywny.
- Krytyka Rosji lub wsparcie Ukrainy → `sent_rosja = negatywny`.
- Obrona rosyjskiego stanowiska / usprawiedliwianie agresji → `pozytywny` (lub neutralny, jeśli tylko „rozumie” – obniż pewność).
- Informacja bez oceny → `neutralny`.
- Gdy UE jest tylko adresatem postulatu („UE powinna dać więcej środków”) → zwykle `neutralny`/`mieszany` (zależnie od oceny dotychczasowych działań).
Uwaga: sentyment wobec UE ≠ stance (stance łączy ocenę z członkostwem i integracją); oczekujemy silnej, ale nie pełnej korelacji.

## 6. Pola techniczne
`rt` (0/1), `confidence` (1–3), `uzasadnienie` (jedno zdanie), `codebook_version`, `coder`. Od v1.1 także `kierunek` (rozdz. 3b).

## 7. Przykłady (ilustracyjne, skonstruowane)
| Wpis | stance | target | frames | polexit_fn | blame | sent_ue | sent_rosja |
|---|---|---|---|---|---|---|---|
| „Polexit to bajka. Nikt przy zdrowych zmysłach nie chce wychodzić z UE.” | europragmatyzm | brak | inna | odparcie | brak | pozytywny | – |
| „Czas na Polexit! Bruksela nas okrada i dyktuje, co mamy jeść.” | eurosceptycyzm_twardy | zasada | suwerennosc; ekonomia | postulat | bruksela | negatywny | – |
| „Pakt migracyjny to dyktat Brukseli, rząd Tuska się ugina.” | eurosceptycyzm_miekki | praktyka | suwerennosc; tozsamosc | – | bruksela; tusk_ko | negatywny | – |
| „Dziś w PE głosowanie nad rezolucją o Ukrainie. Poprzemy.” | neutralny | brak | bezpieczenstwo | – | brak | neutralny | negatywny/neutralny (wg treści) |
| „Putin to zbrodniarz, UE musi wzmocnić sankcje.” | europragmatyzm | brak | bezpieczenstwo | – | rosja | pozytywny | negatywny |
| „PiS prowadzi Polskę do Polexitu, ale my nie pozwolimy.” | euroentuzjazm | brak | suwerennosc | oskarzenie | pis | pozytywny | – |

## 8. Wartości zapisu w CSV/bazie
- `stance`: `euroentuzjazm | europragmatyzm | eurosceptycyzm_miekki | eurosceptycyzm_twardy | neutralny | nie_dotyczy`
- `target`: `zasada | praktyka | przyszlosc | brak`
- `frames`: `suwerennosc | tozsamosc | ekonomia | bezpieczenstwo | praworzadnosc | niemcy | inna | brak` (1–2, rozdzielone `;`)
- `polexit_fn`: `oskarzenie | odparcie | postulat | scenariusz | inne` lub puste
- `kierunek` (v1.1): `poglebianie | status_quo | oslabianie | rozszerzenie | nie_dotyczy`
- `blame`: wartości z rozdz. 4, `;`
- `sent_ue`, `sent_rosja`: `pozytywny | negatywny | neutralny | mieszany` lub puste

## 9. Dziennik zmian
- v1.1 (2026-10-28) – dodano wymiar 4 `kierunek` (rozdz. 3b); zawężono ramę `suwerennosc` do jawnych odniesień do kompetencji (rozdz. 2); dodano rozdz. 10 z propozycjami doprecyzowań (proponowane, do zatwierdzenia). Model zakodował `kierunek` dla 292 wpisów pilotażu (coder `model_v1_1`); pozostałe wymiary przeniesiono z kodowania v1.0 bez ponownego kodowania.
- v1.0 – wersja wyjściowa (pilotaż). Dodano etykietę `brak` w ramach (wpisy bez argumentu). Po pilotażu: uzupełnić reguły o przypadki trudne (patrz raport) i podnieść wersję do v1.1.

## 10. Propozycje doprecyzowań v1.1 – **proponowane, do zatwierdzenia**
Poniższe zasady wynikają z trudnych przypadków pilotażu (numery = `sid` w `pilot_sample.csv`). **Nie obowiązują do czasu zatwierdzenia**; jeśli zostaną przyjęte, kodowanie pilotażu należy poprawić (wersja v1.2).

**P1. Wyjście z ETS ≠ polexit** *(proponowane, do zatwierdzenia)* – „wyjście z ETS”, „opuszczenie systemu ETS” to postulat dotyczący jednej polityki UE. Nie koduje się `polexit_fn`, a `stance` ≠ `eurosceptycyzm_twardy` (zwykle `eurosceptycyzm_miekki`, `target = praktyka`); w wymiarze 4 → `oslabianie`. Przykłady: #14, #154, #209.

**P2. Nowa kategoria `kontrargument` w `polexit_fn`** *(proponowane, do zatwierdzenia)* – merytoryczny argument przeciwko postulatowi wyjścia lub cudzemu pomysłowi wyjścia/„drogi Norwegii” (koszty, skutki), bez oskarżania kogokolwiek o chęć polexitu i bez odpierania takiego oskarżenia. Różnica: `odparcie` = „to nieprawda, że chcemy wyjść”; `oskarzenie` = „oni chcą wyjść”; `kontrargument` = „wyjście byłoby złe, bo…”. W v1.0 takie wpisy kodowano `inne` (#236). Dodatkowo: **oskarżenie niejawne** (aluzja, np. #172: „polska prawica przekonuje, że lepiej zostać na zewnątrz”) = `oskarzenie` z pewnością ≤ 2.

**P3. Reguła sarkazmu** *(proponowane, do zatwierdzenia)* – (a) kodujemy zamierzony sens, gdy sarkazm jest jawny (cudzysłów ironiczny, „jak cudownie”, emoji 🤦/🤡, przesadna pochwała); (b) cel ironii ustalamy z tekstu: ironia wobec krajowego przeciwnika nie zmienia `stance` wobec UE (por. R3); (c) gdy cel ironii jest niejasny bez kontekstu – `confidence = 1` i, jeśli to możliwe, `nie_dotyczy`/`neutralny`; (d) `sent_ue`/`sent_rosja` koduje się według *zamierzonego* sensu. Przykłady: #274 („How wonderful”), #262.

**P4. Czyste retweety bez komentarza** *(proponowane, do zatwierdzenia)* – RT samych danych/nagłówka/komunikatu (np. #8, #136, #271): `rt = 1`, `stance = neutralny` (jeśli UE jest przedmiotem) lub `nie_dotyczy`, `confidence = 1`, `kierunek = nie_dotyczy`. Jeśli retweetowany tekst ma wyraźną ocenę – kodować według treści, ale `confidence ≤ 2`. W analizach zawsze raportować z RT i bez RT.

**P5. Granica `neutralny` / `nie_dotyczy` / `europragmatyzm`** *(proponowane, do zatwierdzenia)* – drzewko decyzyjne: (1) UE (instytucje, polityki, członkostwo) jest *przedmiotem* wypowiedzi? Nie (tło, miejsce, cel w polemice krajowej) → `nie_dotyczy`. (2) Jest ocena lub postulat? Nie → `neutralny`. (3) Ocena instrumentalna, akceptacja członkostwa, postulat adresowany do UE („UE powinna…”) → `europragmatyzm`; ton odrzucenia → miękki eurosceptycyzm; poparcie bez zastrzeżeń → `euroentuzjazm`. Dodatkowo: tytuł dokumentu lub nagłówek zawierający ocenę (np. „kapitulacja”) traktujemy jako wartościujący (nie `neutralny`); adresat postulatu („UE powinna dać środki”) to nie `neutralny`. Wątpliwe przypadki: #271, #276, #286.

**P6. Polemika krajowa o praworządność = `nie_dotyczy`** *(proponowane, do zatwierdzenia)* – spory o KRS, TK, Ziobrę, prokuraturę, sądy krajowe i ataki na PiS/Tuska w ramie `praworzadnosc` nie dotyczą stosunku do UE → `stance = nie_dotyczy`, `kierunek = nie_dotyczy`, `sent_ue` puste, o ile UE nie jest oceniana wprost; wzmianka o członkostwie „na marginesie” (np. #263) nie zmienia kodu. Rama `praworzadnosc` pozostaje właściwa. Dotyczy też wpisów, w których krytyka „Zielonego Ładu” jest wyłącznie zarzutem wobec PiS (#4, #99, #155).

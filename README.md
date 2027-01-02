<p align="center">
  <img src="logo.svg" alt="Smart Heat Control" width="520"/>
</p>

**Pris- och väderstyrd optimering för värmepumpar, fjärrvärme och varmvattenberedare via Home Assistant.**  
*(English summary below.)*

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://github.com/hacs/integration)
[![GitHub release](https://img.shields.io/github/v/release/tengmo-ab/smart-heat-control?include_prereleases)](https://github.com/tengmo-ab/smart-heat-control/releases)
[![License](https://img.shields.io/github/license/tengmo-ab/smart-heat-control)](LICENSE)

---

## Installation via HACS (rekommenderat)

Klicka på knappen nedan — den öppnar HACS i din Home Assistant-instans och lägger till repot med ett klick:

[![Öppna i HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=tengmo-ab&repository=smart-heat-control&category=integration)

> **Kräver att HACS är installerat.** Om du inte har HACS: [hacs.xyz/docs/use/download/download](https://hacs.xyz/docs/use/download/download)

Efter att repot lagts till i HACS:
1. HACS → Integrations → sök *Smart Heat Control* → Download
2. Starta om Home Assistant
3. Settings → Integrations → Add Integration → *Smart Heat Control*
4. Följ 6-stegs config-flowet och peka ut dina entiteter

### Manuell installation

Kopiera mappen `custom_components/smart_heat_control/` till din HA:s `config/custom_components/` och starta om.

---

## Vad är detta?

Smart Heat Control är en HACS-integration som lägger ett intelligent styrlager *ovanpå* dina befintliga värme-entiteter i Home Assistant. Den läser ditt elpris (Nord Pool / Tibber / ENTSO-e), väderprognos, solelöverskott och kompressor-/tillsatseffekt, och skriver tillbaka till en `climate.*`-entitet, en `number.*`-entitet (värmekurva), och en `number.*`-entitet (varmvattenbörvärde) för att flytta elkonsumtionen till billiga timmar utan att förlora komfort.

Logiken kommer från en YAML-automation som körts dagligen i 2 år på en Comfortzone RX95 frånluftsvärmepump. v2 abstraherar bort märkesberoendet: integrationen jobbar mot *roller* (climate-entitet, värmekurv-number, varmvatten-number, kompressoreffekt-sensor osv.) som du pekar ut i ett config-flow vid installationen — den fungerar därmed mot Comfortzone, Nibe, IVT, Thermia, Mitsubishi, eller en kombination av fjärrvärme + separat varmvattenberedare.

## Designprinciper

1. **Allt är valfritt utom själva värmesystemet och utomhustemp.** Saknar du väderprognos? Logiken faller tillbaka på prisstyrning. Saknar du Nord Pool? Logiken kör väderanteciperad reduktion. Saknar du både och? Integrationen sätter dina standardvärden och avstår från optimering — komforten är säker, du förlorar bara besparingen.
2. **Tillfälligt trasiga sensorer ska inte krascha optimeringen.** Varje upstream-läsning som rapporterar `unavailable`/`unknown` eller är utanför rimligt intervall behandlas som `None`, och den specifika gren som behöver värdet inaktiveras tills nästa cykel. Andra grenar fortsätter köra.
3. **Den 2-åriga ordningsföljden är lag.** v2 är en 1:1-portering av kaskaden — inga "förbättringar" smygs in utan explicit godkännande.
4. **Stabila strängar för stats.** Modes (`Default`, `Cheap Price Intensify`, `Price Peak Reduction`, `Weather Anticipation Reduction`, `Mid-day Boost`, `Night Boost`, `Legionella Boost`, `Heating Priority`) byts inte utan migrationsplan eftersom de hamnar i HA:s state-historik.
5. **Anti-flap-hysteres för kompressorns skull.** Modes har en demand-nivå (Cheap Price > Default > Weather Anticipation > Price Peak; för VV: Legionella > Boost > Default > Heating Priority/Price Peak). *Nedgraderingar* (mot lägre demand) släpps alltid igenom omedelbart — du missar aldrig en pristopp eller en forcerad backoff. *Uppgraderingar* (mot högre demand) blockas i 20 minuter från senaste exit ur den mode du försöker gå tillbaka till, så att kompressorn inte accelereras-och-bromsas i 5-minutersintervall när priser/villkor pendlar nära en tröskel. Manuell switch-toggle (Master, Cheap Price, Price Peak, Weather, Summer Mode, Legionella, Survive on Solar, eller den bundna Extra-HW) bypassar cooldown:en — användarintention slår alltid igenom direkt.
6. **Anti-overheat-override (v2-avvikelse).** Weather Anticipation triggar oavsett pris/tid när inomhus-max under senaste timmen är ≥ default+1°C **och** dagens prognoserade högsta är ≥ 12°C **och** det inte är vinter. Förhindrar att huset pre-heatas på billiga nattimmar inför en morgon-pristopp när solen ändå kommer värma huset under dagen. V1 krävde alltid `current_price ≥ today_avg` för Weather Anticipation; v2 behåller den regeln som baseline men tillåter override:n när överhettningsrisken är tydlig.
7. **Summer mode är en *regim*-detektor, inte ett stickprov (v2-avvikelse).** Inspirerad av Comfortzones inbyggda sommarfunktion, men med rikare data: när väderregimen säger "byggnaden behöver ingen köpt värme" triggas Weather Anticipation Reduction oavsett tid eller pris. **VV-logiken är oförändrad** — endast climate-grenen påverkas av denna gate.

   Signalen är **prognosens dygnsmedel** — `(högsta + lägsta) / 2` — viktat 60/40 över idag och imorgon. Dygnsmedlet saknar dygnscykel och bär säsongen i sig självt: en septemberdag 17/7 ger 12°C medan en junidag 20/13 ger 16.5°C, trots att båda "känns" som en 17-20-gradig eftermiddag. Ingen kalender, inget datum, ingen inställning att skruva på.

8. **Dynamisk hysteres som skalar med dygnsamplituden.** Gaten är en Schmitt-trigger: `exit` är ett fast komfortgolv (dygnsmedel < 12.5°C → huset vill ha grundvärme oavsett hur fin eftermiddagen ser ut), och `enter` ligger ett *band* ovanför. Bandet är inte konstant utan skalar med prognosens dygnsamplitud — exakt den storhet som gjorde den gamla detektorn brusig:

   | Årstid | Amplitud | Band | Enter | Exit |
   | :-- | --: | --: | --: | --: |
   | Midsommar | 6-8 K | 1.8-2.4 | 14.3-14.9 | 12.5 |
   | September | 10-11 K | 3.0 | 15.5 | 12.5 |

   Mellan `exit` och `enter` hålls föregående tillstånd — prognosbrus och dygnsrullningen av prognosindex kan inte toggla gaten. Trösklarna syns som attribut (`regime_temp_c`, `enter_above_c`, `exit_below_c`) på `binary_sensor.<enhetsnamn>_summer_mode_active`.

   **Bakgrund:** första implementationen (0.3.0) gatade på rullande 6 h utomhus-max mot en fast 12°C-tröskel. Det håller juni-augusti när natt-minimum ligger över tröskeln, men i höstväder är dygnsamplituden 9-11 K — samma signal korsar tröskeln **två gånger per dygn**, varje dygn. Summer mode föll ur på småtimmarna och kom tillbaka framåt förmiddagen, i veckor. En detektor vars insignal har en dygnscykel kan inte beskriva en årstid hur mycket hysteres man än lägger ovanpå. Samma sak gällde `future_highest_temp`, som byter från idag till imorgon kl 16 — gaten använder därför explicita kalenderindex.

9. **Entry är strängt, exit är snabbt.** Dagens och morgondagens högsta, uppmätt 6 h utomhus-max och en giltig inomhusavläsning är **entry-only**-kontroller — de kan aldrig tvinga fram en *exit*, eftersom en exit driven av en signal med dygnscykel är just buggen ovan. Tre saker verkar omedelbart åt båda håll: vinter, Summer Mode-switchen, och inomhusgolvet (`default - 1.0°C`). Komfort och användarintention slår alltid regimen. Saknas prognosen (omstart, väderentitet som laddar om) hålls föregående tillstånd i stället för att falla till `off` — vid kallstart är utgångsläget `off`, dvs huset får grundvärme tills den varma regimen är positivt bekräftad.

10. **Manuell override av summer mode.** `switch.<enhetsnamn>_summer_mode` (på som default) stänger av *enbart* summer-gaten; resten av kaskaden löper vidare oförändrad. Binärsensorn exponerar `manually_disabled` så du ser om `off` beror på vädret eller på dig. Toggeln räknas som user-action och bypassar anti-flap-cooldown — beslutet räknas om vid nästa cykel, inte om 20 minuter.
11. **HW Aux Guard — håll elpatronen borta från varmvatten när det är kallt.** Vid ≤ -5°C (med värmekurva 4.0 / inne 20-21°C) plockar en RX95 in elpatronen när den växlar till varmvatten, även med lägsta VV-prioritet: pumpen jäktar klart VV för att hinna tillbaka till ett värmebehov den upplever som akut. Guarden sänker det behovet medan VV-sessionen pågår, och gör sessionen kortare. Switch **HW Aux Guard** (av som default) + number **HW Aux Guard Outdoor Threshold** (heltal, default -5°C).

   - **Armeras** när pumpen står i `Making Hot Water`, utomhus ≤ tröskeln, inne ≥ `default − 1.5°C`, och elpatronen (≥ 100 W) setts under sessionen eller inom 15 min före den (den kör då redan och följer med in i VV).
   - **Värmebehov:** inne-mål och värmekurva sätts till `min(kaskad − 1, default − 1)`. Första termen gör att den biter även när kaskaden redan sänkt — en pump som tar in elpatronen vid −1.5 måste se −2.5 innan något händer. Andra termen gör att den biter när kaskaden *höjer* (Cheap Price 22°C / 6.0 skulle annars bara bli 21 / 5.0, fortfarande över default). Aldrig mer än 3 under default (21 → 18°C, 4.0 → 1.0), och aldrig högre än kaskaden själv valt. Räknas om från kaskaden varje cykel, så sänkningen ackumuleras aldrig.
   - **Kortare VV-körningar:** VV-målet sätts på samma sätt till `min(kaskad − 5, default − 5)`, golv 40°C — samma värde som kaskaden själv skriver när elpatronen drar över 1 kW (v1-gren 7). Den grenen finns alltså redan, men reagerar på elpatronens *momentana* effekt: så fort den tystnar studsar VV-målet tillbaka till 45-50°C mitt i körningen. Guarden håller VV-målet nere hela sessionen **och 60 min efter** — att återställa fullt börvärde precis när pumpen nått det sänkta skulle få den att starta en ny VV-körning direkt, en stopp/start-loop orsakad av vårt eget tak.
   - **Spärren håller hela sessionen.** Det är sänkningen som får elpatronen att slå av — släpper man när den tystnat återställs behovet och den kommer direkt tillbaka. Sessionen slutar omedelbart när pumpen går tillbaka till `Heating` (värmebehovet återställs då direkt); i andra lägen (`Idle` mellan kompressorcykler, `Defrosting`, sensor otillgänglig) först efter 10 min.
   - **Komfortskydd på uppmätt temperatur, inte på börvärden:** faller inne under `default − 1.5°C` släpps värmesänkningen för resten av sessionen (ingen återarmering runt golvet), liksom efter max 90 min. VV-taket ligger kvar — att avsluta VV fortare är just vad ett kallt hus behöver.
   - **Släpper allt direkt, inklusive efterhållningen,** om switchen eller Master slås av, om en legionella-boost är aktiv *eller startar i samma cykel*, eller om Extra VV är på. De två sista är VV-körningar där elpatronen *ska* gå — hög temperatur by design — och de kan vara långa. En Legionella Boost-VV-beslut rörs aldrig, även i cykeln som startar den.
   - **Händelsestyrd:** utöver 5-minuterspollningen körs cykeln direkt på de få tillståndskanter spärren bryr sig om — pumpen går in i VV när det är kallt, elpatronen passerar 100 W uppåt under en oarmerad session, eller pumpen går VV → Heating medan värmesänkningen är på. Max en sådan cykel per 60 s; en kant inom fönstret slås ihop till en efterföljande cykel i stället för att tappas. Med spärren avslagen, eller när det är varmare än tröskeln, blir det inga extra cykler alls. Extra cykler lägger inte till sampel i de rullande medelvärdena (kompressoreffekt, uppvärmningsandel), och cykler kan inte längre överlappa varandra.
   - Appliceras *efter* anti-flap-lagret: en hållen mode (blockerad uppgradering) spelar upp förra cykelns mål och skulle annars kunna maskera sänkningen i upp till 20 min.
   - `binary_sensor.<enhetsnamn>_hw_aux_guard_active` visar `heating_demand_lowered`, `hot_water_setpoint_lowered`, `hw_session_started`, `hw_setpoint_hold_until`, `elpatron_last_on` och `last_release_reason`, så varje session går att förklara i efterhand.
   - Kräver att `pump_activity_sensor` och `aux_power_sensor` är bundna (elpatronens effekt i W — för Comfortzone "Addition effect", inte "Estimated aux power consumption" som är fläkt + standby).

12. **Varmvattenplaneraren — duschar per dygn i stället för ett börvärde.** Switch **Hot Water Planner** (av som default; av = v1-kaskaden för varmvatten, orörd). Du anger hur många duschar hushållet vill ha tillgängliga per dygn (**Showers Per Day**, heltal — i praktiken antalet som duschar hemma) och hur många en full tank räcker till (**Showers Per Full Tank**, default 2). Planeraren fyller tanken för det i dygnets billigaste fönster, toppar upp den inför duschtimmarna om den hunnit svalna, och låter den annars vara.

    **Bakgrund (RX95, 1 okt–11 nov 2026):** v1-kaskaden flyttar ett börvärde 45–55°C med priset. Pumpen fyller på så fort tanken ligger ~1,5°C under börvärdet, så varmvatten producerades 7 gånger per dygn — mest småpåfyllningar av stilleståndsförlust — och en dusch värmdes tillbaka direkt, mitt i kvällens pristopp. 41 av periodens 47 kWh elpatron gick i de varmvattenpassen, och 55 av 58 pass med elpatron startade inom 20 min efter att kompressorn gått på maxvarv för värmen.

    - **Duschar känns igen i tanktemperaturen.** Givaren sitter lågt: en dusch sänker den 10–30°C på 10–20 min (1–3,6°C/min mot stilleståndsförlustens 0,005). En tappning börjar vid fall ≥ 0,25°C/min och pågår så länge fallet är ≥ 0,08°C/min. Totalt fall ≥ 15°C (eller slut under 35°C efter ett tydligt fall) = en dusch, 6–15°C = en halv, 3–6°C = småtappning. Detektorn går alltid när en tankgivare är bunden, även med switchen av. **Längden räknas också (0.13.2):** en dusch ur en full tank når inte alltid ner till givaren — 13 dec 2026 tog en 15 minuters dusch tanken bara 50,6 → 45,3°C (0,2–0,6°C/min hela tiden), medan en tre minuters tappning föll lika långt och sedan sjönk 0,1°C/min medan tanken blandades. Minst 8 minuter i duschtakt (≤ −0,15°C/min) och minst 3°C fall är därför en hel dusch. **Duschar medan pumpen värmer tanken (0.14.0)** syns knappt som ett fall — värmen döljer dem — men de bromsar stigningen. I varmvattenläge stiger givaren med kompressorn ensam 0,19°C/min i median (0,06–0,42), med elpatronen till ~0,9. 9 dec 2026 bromsade en dusch under Extra varmvatten (67 Hz + 6 kW) stigningen 0,8 → 0,37 → 0,13 → −0,1°C/min. Räknas bara där värmen som tillförs är känd och hög: pumpen i varmvattenläge sedan minst 5 min (inte kompressorns uppstart), kompressorlast ≥ 45 %, tanken minst 3°C under målet (setpoint, eller pumpens max under Extra varmvatten), och vanliga detektorn tyst (ett fall den ser räknar den själv). Då är en stigning ≤ 0,25°C/min med elpatronen, eller ett fall ≥ 0,05°C/min med bara kompressorn, en tappning: 5 min en halv dusch, 9 min en hel. Attributet `hidden` på tappningen i `Showers Today`. Inga träffar på 45 dagars historik utan sådana duschar; Extra varmvatten-läget finns inte i historiken, så 9 dec kontrollerades separat. På 43 dygn gav det 1,45 duschar per dygn i stället för 1,15; sparade tappningar räknades om ur historiken. **Dusch ur en tank över default (0.18.0):** ur 60°C räcker mindre varmvatten till varje dusch, så kallfronten når knappt givaren (26 dec 2026: 12 min dusch, 59,2 → 57,2°C). Ett fall på minst 1,8°C från minst default + 5°C, när pumpen inte gör varmvatten, räknas därför som en dusch.
    - **Fyra lägen:** `Shower Reserve` (börvärdet på pumpens minimum 30°C — inga småpåfyllningar, och efter en dusch lyfts bara den kalla botten dit), `Planned Production` (dygnets påfyllning, och toppningen inför duschtimmarna, i billigaste sammanhängande fönster av kvartspriser), `Shower Refill` (en dusch väntas i dag och tanken rymmer mindre än en), `Mid-day Boost` (solöverskott: default + 5°C).
    - **Duschdygnet** räknas från 04:00. Påfyllningen ska vara klar till *klar-timmen*: timmen före vilken högst 5 % av hushållets duschar har börjat (lärs in från 60 dagars tappningar, 06:00 tills åtta duschar är kända). Påfyllningen läggs inom 6 h före klar-timmen, så att tanken fortfarande är (nästan) full när dygnet börjar. Mellan 04:00 och klar-timmen behöver tanken bara räcka till det som återstår i dag.
    - **Hur många duschar finns i tanken (0.7.0).** Att räkna tappningar räcker inte: en tank som fylldes till 50°C på morgonen har svalnat till 45–46°C på kvällen, och det är en dusch, inte två. `Showers Available` följer därför temperaturen: *Showers Per Full Tank* gäller vid default-temperaturen, vatten på 40°C eller lägre är inget duschvatten, och däremellan är det linjärt (default 50°C och 2 duschar per tank → 0,2 dusch per grad: 47,5°C = 1,5, 45°C = 1). Så länge inget tappats sedan tanken senast värmdes igenom talar givaren för hela tanken. Efter en tappning har kallfronten nått givaren, som då säger lite om varmvattnet ovanför — det antas hålla temperaturen tappningen började från (minus 0,3°C/h), och tappningarna sedan dess dras av (en pågående räknas direkt, både som tagen och som borta ur tanken). Värms tanken tillbaka dit, eller till full (default − 2°C), är den en vattenmassa igen.
    - **Toppning och påfyllning under dagen.** Tanken *täcker* de duschar som återstår i dag om det fattas högst en halv dusch (2 återstår, tank för 2 → minst 47,5°C). Gör den inte det, och en *duschtimme* återstår i dag — en timme på dygnet med minst 8 % av hushållets kända duschar (attributet `shower_hours`; innan åtta duschar är kända räknas alla timmar) — värms den. Rymmer den minst en halv dusch är det en toppning (`topping_up`) i billigaste fönstret under de tre timmarna före duschtimmen — under en duschtimme direkt — som väntar på ett lugnt läge för kompressorn precis som dygnets påfyllning. (En toppning är 0,2–0,4 kWh, så *när* den görs betyder mer än kvartspriset: görs den vid lunch har tanken tappat 2°C igen till kvällen.) Rymmer den mindre än en halv dusch är det en påfyllning (`Shower Refill`), som startar direkt och inte hålls tillbaka av maxvarv eller elpatron. Efter dygnets sista duschtimme görs inget mer för i dag; då planeras bara nattens påfyllning.
    - **Exempel, 2 duschar/dygn och tank för 2:** påfyllning till 50°C i nattens billigaste fönster → vid lunch har tanken svalnat till 47,5°C (1,5 dusch) → toppning i billigaste halvtimmen under de tre timmarna före första duschtimmen → dusch 19:00 från ~48,5°C lämnar ~0,7 dusch, vilket täcker den som återstår → dusch 20:00 → påfyllning i natt. Hade första duschen i stället tagits ur en tank under 47,5°C blir mindre än en halv kvar, och tanken fylls på direkt. Vill man ha påfyllning efter varje dusch: höj *Showers Per Day* över det tanken rymmer (3–4) — då toppas tanken upp direkt efter en dusch så länge fler återstår. Med 0 hålls bara reserven.
    - **Prismarginal (0.8.0, 0.9.0).** Ett fönster räknas som billigt nog när dess snittpris ligger nära det billigaste: inom 15 % av *totalpriset* (spot + **Price Adder**), minst 15 öre, och minst 10 % av prisspannet (så en platt natt är billig rakt igenom, och med botten 17 öre och topp 378 öre räknas 40 öre som billigt). Produktionen startar vid första billiga-nog-kvarten i stället för exakt på botten — några ören är inte värda att missa natten för, och det ger utrymme att vänta in ett lugnare läge. (18 nov 2026: natten låg på 81–100 öre, påfyllningen planerades till botten 03:45, sköts upp där och hamnade 06:50 på 200 öre.)
    - **Elpatronen hålls utanför — men inte till vilket pris som helst:** en produktion *startas* inte när kompressorn gått på maxvarv de senaste 20 min eller elpatronen varit på de senaste 15 — den väntar på ett lugnare läge, men bara så länge en billig-nog-start finns kvar, högst 6 h, aldrig när tanken är tom och en dusch väntas, och inte alls när kompressorn legat på max i över 2 h (en kall natt — något lugnare läge kommer inte; då accepteras också elpatronen under produktionen, eftersom värmen som varmvattnet tar från huset ändå måste komma från elpatronen senare, och nu är det billiga fönstret). Kommer elpatronen på under en produktion avbryts den och provas igen efter 45 min (högst två gånger) — men bara om det nya försöket fortfarande hamnar på en billig-nog-kvart; annars får elpatronen hjälpa till några minuter, vilket är billigare än att skjuta hela påfyllningen in i dyra timmar.
    - **Värmen backar medan duschvattnet görs (0.8.0).** Under en planerad produktion (påfyllning, toppning, påfyllning efter dusch) sänks inne-målet till 0,5°C *under aktuell innetemperatur* och värmekurvan ett steg (aldrig mer än 3 under default, och bara nedåt). Medan RX95 gör varmvatten får värmekretsen ingenting och värmeunderskottet (gradminuter) växer — efter en natt på maxvarv tar pumpen då in elpatronen inom minuter (18 nov 06:05 varmvatten, 06:08 elpatron 6 kW). Med lägre värmebehov växer underskottet långsammare och varmvattenkörningen får gå klart. Släpps direkt när produktionen är klar, när huset blivit kallt (inne under default − 1,5°C) eller 4 h efter att pumpen börjat göra varmvatten — lika länge som en produktion får pågå. (Till 0.16.0 gällde 2 h från att börvärdet höjdes: 24 och 25 dec 2026 släppte sänkningen mitt i påfyllningen, inne-målet gick från 20,7 till 22,2°C och elpatronen kom 160–168 min in.) En legionella-boost räknas som en produktion (0.17.0). Attribut `heating_lowered` på `Hot Water Plan`.
    - **Försök: värmen backar redan före (0.16.0).** Switch **Hot Water Pre-Lowering** (av som default). Efter timmar på maxvarv bär pumpen på ett värmeunderskott när den byter till varmvatten, och det kallar in elpatronen: 23 nov–22 dec 2026 drog varmvattenpass efter mer än halva tiden på max 0,79 kWh elpatron per timme, pass med marginal 0,31. Samma sänkning som under produktionen börjar därför upp till 45 min före den planerade starten, och medan en produktion väntar på en lugnare kompressor — bara om kompressorn gått på max minst halva tiden de senaste 2 h (eller nyss), högst 75 min, sedan tidigast 2 h senare, och inte när inne ligger under default − 1,5°C. Påfyllning direkt efter en dusch kan inte förutses och berörs inte. Om det hjälper är inte visat: med **Pre-Lowering Every Other Day** sänks bara varannan dag (12–12), och dagarna emellan går igenom samma bedömning utan att något ändras. Sensorn `Hot Water Pre-Lowering State` visar `lowering`, `control` eller `off`.
    - **Kompressorn först, elpatronen när den behövs (0.18.0).** RX95 kallar in elpatronen på värmeunderskottet, som växer med *tiden* i varmvatten. Därför avgör hur mycket som är kvar att värma (till default) och hur kallt det är:

      | Kvar att värma | Mildare än −5°C | −5°C och kallare |
      |---|---|---|
      | högst 10°C | kompressorn; paus 15 min om elpatronen kommer, högst 3 gånger | samma |
      | mer än 10°C, dusch nära | paus, högst 3 gånger, sedan får den gå | elpatronen får gå |
      | mer än 10°C, ingen brådska | stoppa och försök igen om 45 min, högst 2 gånger | elpatronen får gå |
      | över default (55/60°C) | klart när elpatronen kommer | samma |

      Vid ungefär −6°C tar huset hela kompressorn (~125 W/°C mot 3,5 kW), och då vinner en paus inget. 55 och 60°C får nu väljas även när kompressorn går på max, om det är mildare än −5°C. När elpatronen avslutat en produktion ligger värmen kvar sänkt i 45 min. I oktober 2026 (+6 till +16°C) gick kompressorn ensam till ~60°C i ett tiotal pass; nov–dec kom elpatronen in i de flesta pass över 55°C, men då var värmen inte sänkt hela vägen. Under −3°C finns inga mätningar.
    - **Hur lång tid tanken tar (0.18.0, rättad i 0.18.1).** När RX95 växlar från värme till varmvatten går den alltid *ner* i varv (~20 Hz i 5–7 min, även från 95 Hz) och sedan upp till ett av två lägen, ~32 eller ~67 Hz. Vilket beror på hur hårt den gick före växlingen: under 20 Hz blev det höga läget 6 % av passen, 35–50 Hz 67 % och över 75 Hz alla (373 pass utan elpatron, 1 okt–27 dec 2026). Därför går det fortare i kyla: inte för att den fortsätter på värmelägets varvtal, utan för att den oftare väljer det höga läget. Farten sjunker också med tanktemperaturen. 30→60°C på bara kompressorn, i ren varmvattentid: ~2 h 20 min under 0°C, ~3 h 5 min vid +3, ~3 h 45 min vid +7,5 och ~5 h 45 min vid +12; pass på ~25 min med ~20 min värme emellan kan nästan fördubbla den verkliga tiden. Anpassat till 24 fyllningar: rätt i snitt, enskilda ±40 %. (0.18.0 räknade bort startdippen i varje pass och gav 20–35 % för korta tider till 60°C.) En produktion får ta 25 % längre än beräknat (minst 4 h, högst 10 h). Sänkningen av värmen gäller fortfarande högst 4 h.
    - **55°C när natten är billig (0.8.0, 0.9.0).** Dygnets påfyllning värms till 55°C i stället för default när den extra värmen blir billigare nu än senare: på totalpriset (spot + **Price Adder**) högst 80 % av priset under timmarna vattnet används (duschtimmarna det dygnet) — kvoten mellan COP ~2,0 vid 50→55°C och ~2,5 vid en kvällstoppning — och minst 40 öre billigare spot, så vinsten blir värd något. Inte när kompressorn går på max. RX95-kompressorn klarar ~55°C själv (17 nov: 51 → 55,5°C); för mer än så, se 60°C nedan. Den del som ligger över default är frivillig: slår elpatronen till där räknas påfyllningen som klar. Över default räknas bara blandningsvinsten till en dusch på 40°C, (T − kallvatten)/(default − kallvatten) med kallvatten 8°C: 55°C = 1,12 tankar (2,24 duschar med tank för 2), 60°C = 1,24 (0.13.0; tidigare 4 % per grad med tak 25 %, vilket överskattade 55°C och gav 56–60°C ingenting). Legionella till 60°C rider som förut på påfyllningen.
    - **Färskvara:** stilleståndsförlusten är ~7°C/dygn. Vatten äldre än 36 h räknas inte som en dusch. Dygnets påfyllning behövs när tanken, lämnad i fred, inte skulle täcka dygnets duschar vid klar-timmen — och görs inte om för samma morgon när den väl är gjord och inget tappats sedan dess.
    - **Legionella rider på påfyllningen:** med planeraren på startar en förfallen legionella-boost (`legionella_min_days` passerat) när dygnets planerade påfyllning går, i stället för på första billig-eller-snitt-kvarten — annars kunde den starta direkt efter en kvällsdusch och värma en kall tank till 60°C på elpatron till kvällspris. Max-dagar tvingar fortfarande fram den.
    - **Det som går före planeraren**, i v1-ordning: Extra VV-switchen, en pågående legionella-boost, och Heating Priority efter 1,5 h sammanhängande VV (huset har stått utan värme — produktionen återupptas efteråt). Under semester planeras inga duschar förrän 8 h före hemkomst.
    - **Sensorer:** `Showers Today` (med dagens tappningar som attribut), `Showers Available` (med uppskattad topptemperatur `tank_top_temp`), `Last Shower`, och `Hot Water Plan` (läge + skäl, planerat fönster och vad det gäller — `planned_kind` fill/top_up/refill — klar-timme, duschtimmar, senaste produktionens utfall, timprofil).
    - **Price Adder** (öre/kWh, exkl. moms, default 0): energiskatt, nätöverföring och påslag ovanpå spotpriset. Prisjämförelser i procent betyder bara något på totalpriset — 17 öre spot är inte en sjundedel av 120 öre när ~80 öre skatt och avgifter läggs på båda.
    - **Roller:** kräver `hot_water_temp_sensor` och `hot_water_setpoint_number`. `price_tomorrow_sensor` låter planeraren jämföra i kväll mot i morgon bitti (annars antas morgondagen likna i dag), `compressor_load_sensor` (0–100 %) ger maxvarvsspärren, `pump_activity_sensor` och `aux_power_sensor` ger övervakningen av en pågående produktion.
    - **55°C före dagens första dusch när det är billigt (0.12.0).** Rymmer en full tank vid default inte alla dagens duschar (t.ex. 2 duschar, 1,5 per tank) och ingen har duschat än, värms tanken till 55°C i det billigaste fönstret inom 6 h före första duschtimmen — om det på totalpriset kostar högst 80 % av duschtimmarna som återstår (då skulle vattnet annars värmas om mellan duscharna) och är minst 40 öre billigare i spot, samma regel som nattens 55°C. Inte när kompressorn går på max (kalla dagar går värmen först), aldrig på elpatronen (slår den till avslutas toppningen), högst en gång per duschdygn. 27 okt–8 dec 2026 hade mitten av dagen klarat regeln 14 av 42 dagar. **Mid-day Boost** (default + 5°C) är med planeraren på bara solöverskott, som inte finns vintertid.
    - **60°C på kompressorn när det är billigt nog (0.13.0, utan elpatron från 0.17.0).** Tidigare antogs RX95 värma med elpatronen över ~55°C, och 60°C prissattes och tilläts som elpatronvärme. Prov 26 dec 2026 (+6°C ute, värmen sänkt under tiden): 55,9 → 59,9°C på 61 min varmvatten, 32 Hz, 0,5 kWh el, ingen elpatron. Enligt effektmodellen är COP då ~3,1 mot 3,6–4,0 vid 40–50°C. 60°C väljs därför när totalpriset (spot + Price Adder) är högst 70 % av duschtimmarnas (kvoten ~0,8 minus större stilleståndsförlust) och spot minst 40 öre lägre, när kompressorn går på max bara om det är mildare än −5°C (0.18.0). Slår elpatronen till över default räknas produktionen som klar. Gäller både nattens påfyllning och toppningen före första duschen. Håller tanken 60°C i 30 min räknas det också som legionellakörning. Provet är gjort en mild dag; kallt väder är inte provat.
    - **Gångtiden räknar med pumpens pauser (0.13.0).** När pumpen värmt huset mer än halva senaste timmen planeras en produktion som 20 min varmvatten följt av 20 min husvärme om vartannat, så fönstret blir tillräckligt långt (50 min uppvärmning ≈ 90 min). Värme → viloläge → varmvatten räknas också som en paus (20–24 min); viloläge direkt efter varmvatten (avfrostning, omstart, tillbaka inom 6–9 min i 40 fall) har 15 min.
    - **Dygnets toppning före duscharna räknas först när den gått klart (0.13.0).** Ett misslyckat försök (pumpen startade inte, elpatronen vid 55°C-målet) förbrukar inte dygnet: efter 45 min spärr får den ett försök till om det fortfarande är billigt nog, högst två per dygn.
    - **Pumpens egna pauser (0.11.0).** RX95 delar kompressorn: när huset behöver värme lämnar den varmvattnet efter ~15–20 min, värmer huset en stund och kommer tillbaka *om börvärdet fortfarande ligger över tanken* — efter 20 min i median (9–24 min, 36 fall nov 2026). Planeraren räknade det som att pumpen slutat av sig själv efter 15 min och sänkte börvärdet; i 31 av 67 sådana pass hann pumpen aldrig tillbaka (9 dec: nattens påfyllning slutade på 43,6 och 48,7°C i stället för 50). Ut ur varmvatten till `Heating`/`Defrosting` får nu 30 min; till `Idle` (pumpen har verkligen slutat) fortfarande 15.
    - **Duschtimmarna (0.11.0).** Under en känd duschtimme ska tanken täcka dagens återstående duschar på en kvarts dusch när (inte en halv) — nästa dusch är nära. 9 dec: full tank före kvällens första dusch, och den andra 80 min senare ur det modellen kallade "en dusch kvar" räckte inte. Fattas minst en halv dusch väntar toppningen inte på en lugnare kompressor.
    - **Elpatronen pausar i stället för att stoppa (0.11.0).** En påfyllning efter en dusch, en toppning som startat under en duschtimme och en boost avbryts inte när elpatronen slår till — duschen är nära — och låter den inte heller gå vidare, utan pausar: börvärdet ner till reserven i 15 min så att kompressorn hinner ikapp med värmen (värmeunderskottet som kallade på elpatronen krymper, värmen är dessutom sänkt under produktionen), sedan fortsätter den. Att höja börvärdet stegvis hjälper inte: RX95 tar in elpatronen på värmeunderskottet, inte på varmvattenbörvärdet. Dygnets påfyllning och toppningar före duschtimmarna stoppar som förut. Är det bråttom är pumpens Extra varmvatten (med elpatron) det manuella valet.
    - **Knappen `Boost One Shower` (0.11.0).** Värmer tanken för *en dusch till* nu: till den temperatur som rymmer en dusch mer än tanken har (högst 60°C, till 0.16.0 högst 55°C), med värmen sänkt under tiden och elpatronpaus enligt ovan, högst 2 h eller 25 % längre än beräknat (0.18.0). Till skillnad från pumpens Extra varmvatten, som värmer till max med elpatronen (6 kW). Trycks den igen läggs ytterligare en dusch på. Kräver att Hot Water Planner och Master är på. **`Cancel Boost` (0.13.1)** ångrar den: en pågående boost avslutas (`boost cancelled`) och planeraren bestämmer på nytt i samma cykel, som om knappen aldrig tryckts — en påfyllning den ändå skulle ha gjort startar som vanligt.
    - **Begränsning:** pumpens lägsta börvärde är 30°C och givaren visar ~20°C efter en dusch, så pumpen startar alltid ett kort pass direkt efter duschen — det kan planeraren inte flytta. HW Aux Guard (punkt 11) kan kombineras med planeraren för just de passen.

13. **Price Peak — sänk bara där det lönar sig, och bara när pumpen har marginal (0.10.0, v2-avvikelse godkänd 2026-12-08).** v1 sänkte värmen under de 12 dyraste kvartarna per halvdygn. De ligger alltid bredvid andra dyra kvartar, och pumpen tar igen värmen så fort sänkningen släpper — besparingen blev priset under sänkningen minus priset direkt efter, nära noll. **Bakgrund (RX95, 27 okt–8 dec 2026):** 182 öre under sänkningen och 166 de två timmarna efter, 147/150, 189/186; sänkningen kom ofta i 20-minutersbitar; på kalla dagar (kompressorn på maxvarv 57–76 % av tiden) låg varvtalet kvar på max under sänkningen, så den gjorde ingenting. På milda dagar bet den däremot (78 → 14 Hz) utan att innetemperaturen rörde sig mer än 0,2–0,3°C.

    - **Block i stället för dyra kvartar.** Ett block är 1–3 h vars snittpris ligger minst **Price Peak Min Spread** (öre/kWh spot, default 40) över snittet de två timmarna *direkt efter* — då värmen kommer tillbaka. Varje kvart i blocket ska kosta mer än det, och vinsten ska klara att pumpen tar igen värmen på högre varvtal (6 % mer el för den flyttade värmen, räknat på totalpriset med **Price Adder**). Bland alla sådana sträckor tas de som sparar mest (prisskillnad × längd) först, med minst 2 h vanlig värme mellan två block. Blocket hamnar därför där priset faktiskt faller efteråt — ofta i slutet av kvällstoppen, inte i början.
    - **Marginal.** Ett block släpps in bara om kompressorn gått på (nära) maxvarv högst halva tiden de senaste 2 h (`compressor_load_sensor`; utan den avgör 60-minuterssnittet av kompressoreffekten) och elpatronen är av. En kall dag finns inget att ta igen värmen med — en sänkning kyler bara huset eller kallar in elpatronen. Ett insläppt block går till sitt slut (lasten sjunker ju när värmen sänkts; att pröva om skulle bara få beslutet att fladdra).
    - **Komfortgolv.** Faller inne under default − 1°C släpps blocket direkt och inget nytt släpps in.
    - **Oförändrat från v1:** hur mycket som sänks (inne −0,5…−2°C, kurva −0,5…−1,1 beroende på väder och topp-kvart), batteriregeln (ingen sänkning medan hembatteriet laddar ur — då går pumpen redan på lagrad el), billig vinterdag, bridge-to-solar och wait-for-sun.
    - **Sensor `Price Peak Plan`:** läget just nu (`active`, `no_block`, `compressor_at_max`, `electric_heater`, `indoor_low`, `on_battery`, `cheap_winter_day`, …) och attributen `current_block`, `next_block`, `blocks_today`, `blocks_tomorrow` (start, slut, snittpris, pris efteråt, skillnad), `gate_open`, `compressor_max_share`.
    - **Väntat utfall** på samma 6 veckor: 3 h sänkning per dygn i snitt där priset faller efteråt, kalla dagar orörda, cirka 70 kr i stället för ~0 — blygsamt, men utan komfortförlust.

14. **Semester: liten sänkning, en varmvattenfyllning före hemkomsten (0.15.0, omgjord i 0.18.0 och 0.19.0).** `datetime.<enhet>_vacation_end` ska vara *hemkomsten*.
    - **Värmen** sänks **Vacation Setback** (number, default 1°C; kurvan hälften så mycket) och går tillbaka i en rak linje, 24 h per grad: min(setback, timmar kvar / 24). **Bakgrund (RX95, golvvärme i platta, dec 2026):** efter en helg med 2°C sänkning tog det ~28 h nära maxvarv att höja huset 1,7°C, med 3 kWh elpatron sista natten, medan 1°C lägre bara sparar ~1,4 kr per dygn vid +4°C.
    - **Ingen sänkning i kyla (0.19.0).** Räknat på det lägsta av utetemperaturen nu och kommande nattens lägsta: 0 % av sänkningen vid +5°C och kallare, 100 % från +10°C, rakt däremellan. **Bakgrund:** nyårsresan 2026–27 tappade Home Assistant nätet första natten, och pumpen blev stående på den sänkta inställningen. Allt som ska *tas tillbaka* av en automation kan fastna. I kyla sparar 1°C bara ~1 kWh el per dygn, medan pumpen på fullt varv vid 0°C tar igen ungefär 1°C per dygn.
    - **Går Home Assistant ner medan ni är borta** ligger pumpens senast skrivna värden kvar. Sätt då värme, kurva och varmvatten (55°C) i pumptillverkarens app minst två dygn före hemkomsten. Finns en annan värmekälla (t.ex. en luftvärmepump), ställ den på underhållsvärme i den egna termostaten innan ni åker, så att den inte hänger på Home Assistant.
    - **Billig dag före en dyr:** kostar resten av dagen högst 75 % av morgondagen på totalpriset (spot + Price Adder) sänks inget, och **Cheap Price Intensify** får köra. Plattan lagrar den billiga värmen (tidskonstant ~80 h). Annars kör den bara under återgången.
    - **Varmvattnet** görs inte medan ni är borta. Att värma billigt och hålla värmen lönar sig inte: tanken tappar 0,3–0,4°C/h, på fem dygn hela värmen. I stället görs en fyllning i det billigaste fönstret de sista 16 timmarna, klar en timme före hemkomsten. Har tanken inte värmts på 48 h går den till 60°C oavsett pris (ljummet vatten har stått). Legionella-boosten körs inte under semestern.

## Arkitektur

```
custom_components/smart_heat_control/
├── manifest.json          ✅ HACS-metadata
├── const.py               ✅ DOMAIN, CONF_*, defaults, mode-strängar, tröskelvärden
├── config_flow.py         ✅ 6-stegs config-flow (heating → power → pricing → weather → solar → defaults)
├── models.py              ✅ Inputs / Computed / Decision / Health-dataclasser
├── computed.py            ✅ Beräkningslager (1:1-port av v1 variables:-block)
├── price_peak.py          ✅ Price Peak-block (var en sänkning lönar sig)
├── controller.py          ✅ Beslutskaskad (Weather → Price Peak → Cheap → Default + VV + legionella) + HW aux guard-tak
├── hw_aux_guard.py        ✅ VV-sessionsspärr som håller elpatronen borta från kall-VV
├── hw_planner.py          ✅ Duschdetektor + varmvattenplanerare (duschar per dygn, billigaste fönster)
├── coordinator.py         ✅ DataUpdateCoordinator, _read_inputs, _apply, HW-reduktion SM
├── __init__.py            ✅ async_setup_entry / unload
├── hw_pre_lowering.py     ✅ Försök: värmen backar före planerad varmvattenproduktion
├── button.py              ✅ Boost One Shower, Cancel Boost
├── switch.py              ✅ master_enabled, cheap_price, price_peak, weather, summer_mode, legionella, solar, hw_aux_guard, hw_planner
├── number.py              ✅ default_indoor_temp, heat_curve, hw_temp, price_threshold, legionella, hw_aux_guard_outdoor_threshold, hw_showers_per_day, hw_showers_per_tank
├── select.py              ✅ optimization_mode, hw_mode (read-only outputs)
├── sensor.py              ✅ AM/PM-snittpriser, future_highest_temp, days_since_legionella, m.fl. + showers_today, showers_available, last_shower, hot_water_plan
├── binary_sensor.py       ✅ hw_reduction_active, is_evening_expensive, wait_for_sun, is_summer_mode, hw_aux_guard_active
├── datetime.py            ✅ vacation_end, last_legionella_run
└── strings.json           ✅ Config-flow UI-labels
```

## Roller (vad du pekar ut i config-flowet)

| Steg | Roll | Krav | Exempel på format / sensor | Effekt om saknas |
| :-- | :-- | :-- | :-- | :-- |
| Heating system | `climate_entity` | **Krav** | `climate.*` entitet (t.ex. `climate.pump`) | — |
| Heating system | `outdoor_temp_sensor` | **Krav** | Sensor med state i °C (float, t.ex. `6.3`) | — |
| Heating system | `indoor_temp_sensor` | Valfri | Sensor med state i °C (float, t.ex. `22.2`) | Faller tillbaka på `climate.attributes.current_temperature` |
| Heating system | `heat_curve_number` | Valfri | `number.*` entitet (t.ex. state `32`) | Justering av värmekurva avstängd |
| Heating system | `hot_water_setpoint_number` | Valfri | `number.*` entitet (t.ex. state `50.0`) | All HW-styrning avstängd |
| Heating system | `hot_water_extra_switch` | Valfri | `switch.*` entitet (state `on`/`off`) | Detektering av extra varmvatten (VV) avstängd |
| Heating system | `hot_water_temp_sensor` | Valfri | Sensor med state i °C (t.ex. `48.5`) | Vissa HW-grenar förenklas |
| Heating system | `pump_activity_sensor` | Valfri | Sensor med specifikt state: `"Idle"`, `"Making Hot Water"`, `"Heating"`, `"Defrosting"` | VV-reduktion och vissa boost-grenar avstängda |
| Power | `compressor_power_sensor` | Valfri | Sensor med state i W eller kW (numeriskt) | "Full kompressor"-detektering avstängd |
| Power | `aux_power_sensor` | Valfri | Sensor med state i W eller kW (numeriskt) | Tillsatsskydd avstängt — kan ge mer tillsatsdrift |
| Power | `compressor_load_sensor` | Valfri | Sensor med state i % av maxvarv (0–100) | Varmvattenplaneraren kan inte undvika start vid maxvarv (elpatron-närvaro används ensam); Price Peak bedömer marginalen på 60-minuterssnittet av kompressoreffekten |
| Pricing | `price_sensor` | **Krav för prisopt.** | Sensor med state i öre/kWh (t.ex. `119`) | Hela pris-grenen avstängd, väder-only |
| Pricing | `price_today_sensor` | **Starkt rekommenderad** | Sensor med attribut `prices` som en lista av 96 float-värden (eller `data` med dicts) | Utan denna: ingen Price Peak Reduction, ingen AM/PM-split, ingen Expensive Evening-detektion, inget today_avg. Endast `current_price` styr. |
| Pricing | `price_tomorrow_sensor` | Valfri | Samma format som `price_today_sensor`, för morgondagen (tom tills priserna publicerats) | Varmvattenplaneraren antar att morgondagen liknar i dag |
| Weather | `weather_forecast_entity` | Valfri | `weather.*` (t.ex. `weather.smhi`) med ett `forecast` attribut för dygnsprognos | Månadsbaserad winter-fallback, väder-anticipation av |
| Solar/PV | `pv_excess_binary_sensor` | Valfri | `binary_sensor.*` (state `on`/`off`) | Inga PV-överskotts-justeringar |
| Solar/PV | `solar_forecast_today_sensor` | Valfri | Sensor med state i kWh (float, t.ex. `15.5`) | "Survive solar"-läget avstängt |
| Solar/PV | `battery_discharging_binary_sensor` | Valfri | `binary_sensor.*` (state `on`/`off`) | Batteristatus inte med i beslut |
| Solar/PV | `bridge_to_solar_binary_sensor` | Valfri | `binary_sensor.*` (state `on`/`off`) | Bridge-undantag i Price Peak avstängt |
| Solar/PV | `is_sunny_day_binary_sensor` | Valfri | `binary_sensor.*` (state `on`/`off`) | Soldags-heuristik från `weather_forecast.condition` |

## Robusthetstrappa

```
allt fungerar               → full kaskad (Weather > Price Peak > Cheap > Default)
pris saknas tillfälligt     → väder-only (Weather Anticipation + Default)
väder saknas tillfälligt    → pris-only (Price Peak + Cheap + Default)
båda saknas                 → endast Default-grenen, dina default-värden, ingen optimering
indoor/outdoor temp saknas  → safe-mode: skriv inget, logga, vänta på återställning
```

Integrationen rapporterar nedgraderingen via `select.smart_heat_control_optimization_mode` så du ser vilken nivå den jobbar på.

## Roadmap

- [x] Skelett: manifest, const, config_flow, `__init__`, coordinator, models
- [x] Computed-lager (1:1-port av v1 `variables:`-block, kvartalsprisanalys)
- [x] Controller (1:1-port av v1 kaskad — Weather → Price Peak → Cheap → Default + VV + legionella)
- [x] Entity-plattformar (switch, number, select, sensor, binary_sensor, datetime)
- [x] Coordinator med rolling buffers, HW-reduktion state machine, write-only-if-changed
- [x] Engelska översättningar (`translations/en.json`)
- [x] PNG-ikoner för HA 2026.3 local-brands (`brand/icon.png` + `logo.png` + @2x)
- [ ] Svenska översättningar (`translations/sv.json`)
- [x] Varmvattenplanerare: duschdetektering, duschar per dygn, billigaste produktionsfönster (0.6.0)
- [x] Tankmodell: duschar i tanken följer temperaturen, toppning inför duschtimmarna, påfyllning efter en dusch ur ljummen tank (0.7.0)
- [x] Prismarginal, väntan bara inom billiga kvartar, värmen backar under produktion, 55°C vid billig natt (0.8.0)
- [x] Price Adder (totalpris), prismarginal minst 15 öre, elpatron accepteras kalla nätter (0.9.0)
- [x] Price Peak-block: sänk där priset faller efteråt, bara med marginal hos pumpen (0.10.0)
- [x] Varmvatten: pumpens pauser, tätare täckning under duschtimmar, elpatronpaus, knappen Boost One Shower (0.11.0)
- [x] 55°C före dagens första dusch när mitten av dagen är billig (0.12.0)
- [x] 60°C när det är billigt nog, gångtid med pumpens pauser, fysikalisk kapacitet över default (0.13.0)
- [x] Duschar känns igen på längd (0.13.2) och medan pumpen värmer tanken (0.14.0)
- [x] Semester: sänkning som går tillbaka mot hemkomsten, ingen billigvärme borta (0.15.0)
- [ ] Försök: husvärmen sänks före planerad varmvattenproduktion, varannan dag som jämförelse (0.16.0)
- [x] Värmen sänkt under hela varmvattenproduktionen, 60°C utan elpatron (0.17.0)
- [x] Semester med liten sänkning och 60°C före hemkomsten, elpatronregler efter lyft och kyla, tidsmodell efter vädret, duschar ur en 60-gradig tank (0.18.0)
- [ ] Testsvit (`tests/test_controller.py` med scenario per gren)
- [ ] Diagnostik (redacted dump för felsökning)
- [ ] Stats-migrationsguide för existerande v1-användare (comfortzone_settings_controller)
- [ ] HACS-listning (default store)

## Licens

[Apache License 2.0](LICENSE)

---

# 🇬🇧 English summary

Smart Heat Control is a Home Assistant integration that adds price- and weather-aware optimization on top of any heat pump, district heating system, or hot water boiler.

## One-click install via HACS

[![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=tengmo-ab&repository=smart-heat-control&category=integration)

Requires [HACS](https://hacs.xyz) to be installed. After adding the repository: HACS → Integrations → Search "Smart Heat Control" → Download → Restart HA → Settings → Integrations → Add → Smart Heat Control.

## What it does

Reads your spot price (Nord Pool / Tibber / ENTSO-e), weather forecast, PV surplus, and compressor/aux power, and writes back to a `climate.*` entity, a heating-curve `number.*` entity, and a hot-water-setpoint `number.*` entity to shift consumption to cheap hours without losing comfort.

The logic is a 1:1 port of a proven YAML automation that ran for two years on a Comfortzone RX95 exhaust-air heat pump. In v2, it is abstracted to work with any vendor through entity-role bindings in the config flow.

**Price peaks (0.10.0):** the heat is lowered only in 1–3 h blocks whose price is clearly above the two hours right after them (when the heat pump buys the heat back), and only while the compressor has spare capacity — on cold days it is left alone.

**Core idea:** Every upstream entity except the climate entity and outdoor temperature is optional. Missing weather forecast? It falls back to price-only optimization. Missing price? Weather-only optimization. Missing both? It uses safe defaults — comfort is preserved, but savings are forfeited.

## Supported systems

Any heating system exposed as a `climate.*` entity in Home Assistant, including:
- Comfortzone (RX95, etc.) via [comfortzone](https://github.com/tengmo-ab/comfortzone) — the sibling integration I maintain that exposes the Comfortzone heat pump as native HA entities (climate, heat curve number, HW setpoint, pump activity status, etc.) — exactly the roles Smart Heat Control binds to in the config flow.
- Nibe via [ha-nibe](https://github.com/elupus/hass_nibe)
- IVT, Thermia, Mitsubishi, etc. via their respective integrations
- District heating + separate hot water boiler

## License

[Apache License 2.0](LICENSE)

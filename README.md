# Förmedla

Verksamhetssystem för svenska försäkringsförmedlare, med tyngd på liv, pension och försäkringsadministration.

**Det här är en prototyp.** Använd bara påhittade uppgifter tills punkterna under [Före skarp drift](#före-skarp-drift) är lösta.

## Starta

```
pip install -r requirements.txt
streamlit run streamlit_app.py
```

Välj **Starta demo** för en påhittad byrå. Där kan du logga in som förmedlare, som ser sina egna kunder, eller som administratör, som ser hela byrån.

## Vad som finns

| Del | Innehåll |
|---|---|
| Att göra | Förnyelser, klagomålsfrister, fullmakter, rådgivningar och årliga genomgångar. Räknas fram från registret. |
| Kunder | Kundkort med försäkringar, fullmakter, dokument, skador, klagomål, historik och registerutdrag. |
| Rådgivning | Guidad dokumentation som visar vad som återstår och sparar löpande. Låses, får kontrollsumma och blir PDF. |
| Prognoser | Pension med simulering, ersättning vid sjukdom, skydd för efterlevande och kapital per innehav. Räknas ur MIS Life. |
| Offerter | Jämförelse av premie, självrisk och omfattning. Varnar för möjlig intressekonflikt. |
| Administration | Hela beståndet, frågor till bolag via SSEK och inläsning av MIS Life-filer. |
| Personal | Personalrapporter från företagskunder och veckovis avstämning mot MIS Life. |
| Provision | Jämför utbetald provision med avtalade villkor och visar vad som saknas. |
| Rapporter | Standardrapport för försäkringar och egna rapporter med valfria kolumner, filter och summering. Export till Excel och CSV. |
| Byrån | Medarbetare, utbildningstimmar, inläsning av bestånd från andra system och kontroll av låsta dokument. |

## Standarder

Schemana ligger i `formedla/schema` och kommer från [S4I](https://s4i.se/standarder/).

- **MIS Life 2.0** (release 1.2.5): läser bestånd och skapar kundfrågor. Allt kontrolleras mot schemat. Diagnoser, försäkringsfall och löner läses inte in. Uppgifter i andra valutor än kronor räknas inte med.
- **Ersättningsrapportering** (1.1.0 och 1.0.x): läser provisionsfiler och kontrollerar mottagare, totalsumma och dubbletter.
- **SSEK 2.0**: synkrona frågor med TLS 1.2 eller senare, klientcertifikat och signering. Asynkrona svar, signaturkvittering och automatisk spärrkontroll av certifikat stöds inte.

SSEK är testat mot en egen testserver, inte mot något försäkringsbolag. Varje bolag har sin egen WSDL, så räkna med anpassning. Signeringen använder RSA-SHA1 eftersom SSEK 2.0 kräver det.

Certifikat och nycklar läggs som PEM-filer i mappen `certifikat`, eller i den mapp som `FORMEDLA_CERT` pekar ut. De checkas aldrig in.

## Prognoser

Allt bygger på det bolagen har lämnat i MIS Life. Försäkringar som lästes in före den här versionen behöver hämtas på nytt. Allmän pension och ersättning från Försäkringskassan ingår inte. Uppgifter som inte går att tolka säkert räknas inte med, utan visas under "Att kontrollera".

Simuleringen är förenklad: hela premien antas gå till sparande, och arvsvinster, garantier och premieavgifter räknas inte med. Grundavkastningen 1,9 % kommer från Pensionsmyndighetens standard för pensionsprognoser från mars 2022. Basbeloppen för 2026 och 2027 står i `formedla/prognos.py` och behöver fyllas på varje år.

## Personalrapporter och avstämning

Läs in arbetsgivarens lista från Excel eller CSV under **Personal**. Bara valda kolumner sparas, inte filen. Avstämningen hittar anställda utan försäkring, premier för personer som har slutat, försäkrade som inte finns i rapporten och premier som avviker.

Avstämningen körs första gången någon loggar in varje vecka, mot de uppgifter som redan är inlästa. För att även hämta färska uppgifter från bolagen automatiskt, lägg in jobbet i serverns schemaläggare:

```
0 5 * * 1  cd /sökväg/till/appen && python -m formedla.veckojobb --hamta
```

Med `--hamta` läses bolagens svar in utan granskning. Varje företag behöver en giltig fullmakt.

## Rapporter

**Försäkringsrapport** är standard att utgå från. Lägg till och ta bort kolumner, filtrera, sortera och summera, och spara resultatet som en egen rapport. En rapport kan delas med byrån, men var och en ser bara sina egna kunder i den.

Områden och kolumner står i `formedla/rapportdata.py`. En ny datapunkt i systemet behöver läggas till där för att synas i rapporterna. Lösenord, certifikat och innehållet i dokument går inte att ta ut.

### Fråga med egna ord

Med en nyckel till Claude API kan användaren ställa en fråga på svenska och få en rapport. Sätt miljövariabeln `ANTHROPIC_API_KEY` på servern. Utan nyckel fungerar allt annat som vanligt.

- Till Claude går frågan, dagens datum och beskrivningen av tabellerna, aldrig uppgifter ur registret. Kända namn, personnummer, försäkringsnummer och e-postadresser i frågan byts mot platshållare. Felstavade namn och känsliga uppgifter i fritext kan ändå följa med.
- SQL-frågan körs mot en tillfällig kopia i minnet med bara det användaren får se. Den kan bara läsa och avbryts efter fem sekunder.
- Modellen är Claude Opus 5.6, som kräver att Anthropic får spara frågorna i 30 dagar. Om den avböjer en fråga prövas en annan Claude-modell automatiskt.
- Kontrollera svaret. SQL-satsen visas under "Så räknades rapporten".

## Före skarp drift

- **Lagring.** Data ligger okrypterad i en SQLite-fil (`data/formedla.db`, eller `FORMEDLA_DB`). Flytta till en databas med kryptering och backup inom EU. På Streamlit Community Cloud försvinner filen vid omstart.
- **Inloggning.** Lösenord räcker inte. Lägg till BankID eller annan tvåfaktorsinloggning.
- **Gallring.** Kunder kan arkiveras men inte gallras, och anställda som har slutat ligger kvar. Bestäm lagringstider först.
- **Claude API.** Teckna personuppgiftsbiträdesavtal och bedöm överföring till land utanför EU innan nyckeln läggs in.
- **Regelverk.** Kraven i rådgivningsflödet är en tolkning av FFFS 2018:10 och branschpraxis. Låt en compliance-ansvarig granska dem.
- **Underskrift.** Kunden kan inte signera elektroniskt. Kontrollsumman visar om ett låst dokument har ändrats, men är ingen underskrift.

## Tester

```
pip install -r requirements-dev.txt
pytest
```

Affärsreglerna finns i `formedla/regler.py`, databasoperationer och behörighet i `formedla/tjanst.py` och gränssnittet i `formedla/sidor`.

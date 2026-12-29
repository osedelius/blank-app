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
| Offerter | Jämförelse av premie, självrisk och omfattning. Varnar för möjlig intressekonflikt. |
| Administration | Hela beståndet, frågor till bolag via SSEK och inläsning av MIS Life-filer. |
| Provision | Jämför utbetald provision med avtalade villkor och visar vad som saknas. |
| Byrån | Medarbetare, utbildningstimmar, inläsning av bestånd från andra system och kontroll av låsta dokument. |

## Standarder

Schemana ligger i `formedla/schema` och kommer från [S4I](https://s4i.se/standarder/).

- **MIS Life 2.0** (release 1.2.5): läser bestånd och skapar kundfrågor. Allt kontrolleras mot schemat. Diagnoser, försäkringsfall och löner läses inte in. Avgifter, förmåner, försäkringsbelopp och enskilda fondinnehav visas inte ännu.
- **Ersättningsrapportering** (1.1.0 och 1.0.x): läser provisionsfiler och kontrollerar mottagare, totalsumma och dubbletter.
- **SSEK 2.0**: synkrona frågor med TLS 1.2 eller senare, klientcertifikat och signering. Asynkrona svar, signaturkvittering och automatisk spärrkontroll av certifikat stöds inte.

SSEK är testat mot en egen testserver, inte mot något försäkringsbolag. Varje bolag har sin egen WSDL, så räkna med anpassning. Signeringen använder RSA-SHA1 eftersom SSEK 2.0 kräver det.

Certifikat och nycklar läggs som PEM-filer i mappen `certifikat`, eller i den mapp som `FORMEDLA_CERT` pekar ut. De checkas aldrig in.

## Före skarp drift

- **Lagring.** Data ligger okrypterad i en SQLite-fil (`data/formedla.db`, eller `FORMEDLA_DB`). Flytta till en databas med kryptering och backup inom EU. På Streamlit Community Cloud försvinner filen vid omstart.
- **Inloggning.** Lösenord räcker inte. Lägg till BankID eller annan tvåfaktorsinloggning.
- **Gallring.** Kunder kan arkiveras men inte gallras. Bestäm lagringstider först.
- **Regelverk.** Kraven i rådgivningsflödet är en tolkning av FFFS 2018:10 och branschpraxis. Låt en compliance-ansvarig granska dem.
- **Underskrift.** Kunden kan inte signera elektroniskt. Kontrollsumman visar om ett låst dokument har ändrats, men är ingen underskrift.

## Tester

```
pip install -r requirements-dev.txt
pytest
```

Affärsreglerna finns i `formedla/regler.py`, databasoperationer och behörighet i `formedla/tjanst.py` och gränssnittet i `formedla/sidor`.

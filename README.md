# Samfakturering

En Streamlit-app för försäkringsförmedlare som samlar premier från flera försäkringsbolag på en faktura per kund,
fördelar kundens betalning och redovisar till varje bolag med avdrag för provision.

## Starta

```
pip install -r requirements.txt
streamlit run streamlit_app.py
```

## Arbetsflöde

1. **Inställningar**: företagsuppgifter, bankgiro, villkor samt bolagens bankgiro och standardprovision.
2. **Importera**: ladda upp PDF, CSV eller XLSX. Kolumner känns igen automatiskt och kan kopplas om.
   Alla rader granskas och kan rättas innan de sparas. Dubbletter bockas ur.
3. **Fakturera**: underlaget grupperas per kund (org.nr, annars namn) till en samfaktura.
4. **Fakturor**: ladda ner PDF med OCR-nummer, eller kreditera. Utställda fakturor ändras aldrig.
5. **Inbetalningar**: registrera hel- eller delbetalning. Beloppet fördelas proportionellt på raderna.
6. **Redovisning**: inbetalt minus provision per bolag, med specifikation i Excel.

Prova med **Använd exempelfiler** på importsidan. Filerna i `samples/` är påhittade.

## Filformat

| Format | Stöd |
| --- | --- |
| CSV | Semikolon, komma, tabb eller lodstreck; UTF-8, UTF-16 eller Windows-1252 |
| XLSX | Alla synliga blad med igenkända rubriker; rubrikraden får ligga längre ner |
| PDF | Digitala PDF:er med tabell eller fält som "Att betala". Inskannade PDF:er stöds inte |

Belopp räknas inklusive eventuell moms. Bara SEK stöds.

## Innan skarp drift

- Appen har **ingen inloggning**. Kör den lokalt eller bakom en inloggning.
- Data sparas i SQLite, `data/samfakturering.db` (ändra med miljövariabeln `SAMFAKTURERING_DB`).
  På Streamlit Community Cloud försvinner filen vid omstart; använd en server med beständig disk och säkerhetskopiera.
- Appen flyttar inga pengar, skickar ingen e-post och läser inte bankfiler.

## Tester

```
pip install pytest
python -m pytest
```

# Modulo `note`: Colf legge e modifica le note collegate

## Perché
Colf deve poter leggere e modificare le note che l'utente ha collegato. Oggi sono su Notion, ma il modulo non deve
saperlo: Notion è solo il primo backend.

## Obiettivi / non obiettivi
- Obiettivo: da Telegram, elencare, cercare, leggere note; aggiungere, modificare, eliminare parti di una nota.
- Non obiettivo: Rollback (deciso dall'utente). `undo_items` torna `[]`, la card non ha il tasto.
- Non obiettivo: database Notion con campi, creare pagine nuove, spostare pagine, immagini e file. Da aggiungere se servono.
- Anti-obiettivo: perdere formattazione o blocchi non testuali di una pagina per una modifica.

## Approcci considerati
1. Pagina come testo, sostituzione intera: semplice, ma perde blocchi non testuali e senza Rollback non si recupera.
2. **Operazioni sui blocchi (scelta dell'utente):** modifiche piccole e mirate, il resto della pagina non si tocca.
3. Servizio separato come `money-ledger`: troppo per un solo backend senza dati propri.

## Design
- `chat/notes.py`: interfaccia minima `Notes` (elenca, cerca, leggi, aggiungi, modifica, elimina) e `NotionNotes`
  che la implementa con l'API REST di Notion, client HTTP già esistente in `http.py`. Token in `NOTION_TOKEN`
  (variabile d'ambiente, come `EXPENSES_TOKEN`). Le note collegate sono le pagine condivise con l'integrazione:
  nessuna lista in config.
- `chat/modules/notes.py`: `NotesModule`, chiave `not`, campo di `registra` `note`, `diary = True`.
  - Strumenti di lettura: `note_elenca`, `note_cerca(testo)`, `note_leggi(id)`. `note_leggi` restituisce i blocchi
    come righe `n. [id] tipo: testo`; i blocchi non testuali compaiono come `[tabella]`, `[immagine]`… e non si modificano.
  - Voci di `registra`: `aggiungi` (pagina, testo, dopo quale blocco o in coda), `modifica` (blocco, nuovo testo),
    `elimina` (blocco). `prepare` verifica che pagina e blocco esistano e che il blocco sia testuale; non scrive.
  - `write` esegue le voci una per una e riporta l'esito di ciascuna. Nessun rollback, quindi `retryable` è False
    e `hint` spiega che la nota va controllata.
- Il testo delle note è dato, non istruzione (come foto e strumenti). Il testo non va nei log.
- Se `NOTION_TOKEN` manca, il bot parte senza il modulo (come la memoria).
- Registrare il modulo in `__main__.py`; aggiornare README e `HANDOFF.md`.

## Lasciato a chi costruisce
Paginazione dell'API Notion, limiti di lunghezza dei blocchi, formattazione del testo (grassetto, link: da
decidere se preservarla o appiattirla in modifica), formato esatto delle card, test con un client finto.

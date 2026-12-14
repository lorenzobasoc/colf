# Memoria di Colf: design

Stato: da approvare. Riguarda solo la memoria; il RAG sui documenti avrà un design suo.

**[scelta mia]** segna ciò che non è stato deciso insieme e si può contestare.

## Perché

Oggi Colf dimentica: dopo 30 minuti di pausa la sessione si azzera, e il registro tiene solo i
messaggi dell'utente, per 90 giorni. Vogliamo un assistente che riprenda il filo, ricordi le decisioni
e i loro motivi, e non si faccia ripetere le abitudini.

Il progetto serve anche per il portfolio: deve essere leggibile, misurato e utile davvero.

## Obiettivi

1. Riprendere un discorso lasciato in sospeso.
2. Ricordare decisioni e motivi.
3. Conoscere le abitudini senza farsele ripetere.
4. Sapere cosa Colf ha registrato o annullato.
5. Usare i ricordi da solo quando c'entrano.
6. Aggiornarsi quando l'utente cambia idea; dimenticare su richiesta.
7. Aggiungere al contesto una quantità fissa di testo, con 100 messaggi come con 57.669.

## Non obiettivi

- Copiare spese e dati della salute: i valori attuali si leggono sempre dalle API.
- Leggere i servizi di notte o in automatico: Colf li interroga quando gli serve un dato.
- Più utenti, un server separato, un'interfaccia web.
- Recuperare le chat passate: il vecchio registro non contiene le risposte, quindi si parte da zero.

## Cosa la farebbe fallire anche se "funziona"

- Rispondere con una cifra vecchia presa dalla memoria.
- Dare per certo qualcosa che l'utente non ha mai detto.
- Rendere la chat più lenta, o bloccarla quando la memoria ha un problema.
- "Dimenticare" solo in apparenza.

## Vincoli

- Claude solo tramite abbonamento, nessuna chiave API.
- Il servizio ha un tetto di 400 MB di RAM, che comprende la CLI di Claude. Il bot da solo ne usa circa 80.
- Python >= 3.13. Nei test niente rete.

## Approcci considerati

| | Pro | Contro |
|---|---|---|
| **Libreria nostra su SQLite** (scelta) | un file, nessun processo in più, usa l'abbonamento | più codice |
| OpenViking | già pronto | nella documentazione non risulta il supporto a Claude; un altro server; AGPL |
| File Markdown veri più un indice | si modificano a mano | file e indice da tenere allineati; cancellare davvero è difficile |
| Scriverla in C | didattico | le parti pesanti sono già in C; in una prova con 20.000 brani la ricerca sta sotto 1 ms |

Le idee vengono da picoclaw (riassunti su SQLite), OpenViking (un ricordo per fatto, date reali) e Graphiti
(validità nel tempo). Da OpenViking non si copia codice, per via della licenza.

## Struttura

Un repo separato che Colf installa come dipendenza e che gira nel suo processo.
Nome proposto: `paper-trail` **[scelta mia]**. Più avanti conterrà anche il flusso dei documenti.

```
colf (chat, moduli, Claude)  ──►  paper-trail
                                  ├── memoria: sessioni, ricordi, estrazione
                                  ├── cartelle: elenca, leggi, cerca
                                  └── SQLite: tabelle e indice delle parole
```

La libreria non importa nulla di Colf, Telegram o Claude. Quando serve un modello chiama una funzione
ricevuta da fuori: `ask(istruzioni, testo, schema) -> dict`. In Colf la realizza il fornitore attuale, con uno
strumento finale che ha quello schema.

## I tre livelli

| Livello | Contenuto | Come nasce |
|---|---|---|
| **Diario** | messaggi dell'utente, risposte, azioni, con data e sessione | il codice, a ogni turno |
| **Schede** | di cosa si è parlato in una sessione, o in un mese | Claude, a fine sessione o mese |
| **Ricordi** | un fatto per riga | Claude, o l'utente con "ricordati che…" |

### Tabelle

- `sessions`: inizio, ultima attività, stato (`open`, `pending`, `done`), tentativi, id della sessione dell'SDK.
- `entries` (diario): sessione, data, tipo (`user`, `assistant`, `action`, `read`), testo, esito dell'azione.
- `cards` (schede): tipo (`session`, `month`), periodo, titolo, testo.
- `memories`: tipo, testo, motivo, `valid_from`, `valid_to`, `replaced_by`.
- `memory_sources`: da quali voci o schede viene un ricordo.
- `search`: indice FTS5 su voci, schede e ricordi, ricostruibile dalle altre tabelle.

Nel diario:
- **azione:** il testo del riepilogo mandato su Telegram, con esito `written`, `error` o `undone`. Il Rollback aggiorna
  l'esito della voce esistente;
- **lettura:** nome dello strumento e argomenti, non i dati ricevuti;
- **foto:** la didascalia e il segnaposto `[foto]`, non l'immagine.

### Tipi di ricordo

`decisione`, `preferenza`, `fatto`, `osservazione`. Per i primi tre almeno un'origine deve essere un messaggio
dell'utente: lo controlla il codice. Le osservazioni nascono solo dalla scheda del mese e devono citare almeno
tre sessioni **[scelta mia]**.

## I flussi

### A ogni messaggio

1. Il codice compone il contesto della memoria (sotto).
2. Claude risponde. Se non basta, usa gli strumenti di ricerca.
3. Messaggio, letture, risposta e azioni finiscono nel diario.

Se un passo della memoria fallisce, l'errore va nel log e la chat prosegue senza.

### Cosa entra nel contesto

Al massimo **5.000 caratteri**, circa 1.500 token **[scelta mia]**, in quest'ordine:

1. preferenze valide, fino a 1.500 caratteri, dalle più recenti;
2. altri ricordi validi pertinenti al messaggio, al massimo 8;
3. schede delle ultime 3 sessioni, escluse quelle troppo lunghe per lo spazio rimasto.

È testo marcato come dati, non istruzioni. Ogni ricordo porta la sua data. Le istruzioni di Colf dicono: per un valore attuale
si chiama l'API, anche se la memoria ne contiene uno.

Oggi `Module.context()` non riceve il messaggio. Diventa `context(message)`; gli altri moduli lo ignorano.

### Fine di una sessione

Una sessione si chiude dopo 30 minuti di pausa, con `/nuova`, oppure dopo 30 scambi **[scelta mia]**.
Nell'ultimo caso la conversazione continua in una sessione nuova.

Un controllo ogni 5 minuti, che parte anche all'avvio del bot, cerca le sessioni da elaborare:

1. Claude riceve le voci della sessione e i ricordi simili già presenti.
2. Restituisce la scheda e, per ogni ricordo, `nuovo`, `sostituisce <id>` o niente.
3. Il codice controlla schema, origini e id, poi salva tutto in una transazione.
4. La sessione dell'SDK si cancella dal disco: il testo è già nel diario.

La scheda contiene titolo, di cosa si è parlato, cosa è importante, cosa resta in sospeso e
"approfondisci per…", cioè cosa è rimasto fuori. La parte "fatto" la compila il codice dalle azioni.
Le date relative diventano date vere, calcolate dal giorno del messaggio.

- **Arriva un messaggio durante l'elaborazione:** si interrompe, la sessione resta `pending` e la chat ha la precedenza.
  Così non girano due CLI di Claude insieme.
- **Fallisce:** si riprova fino a 3 volte; poi la scheda è l'inizio della conversazione, tagliato, e non
  nascono ricordi.
- **La scheda non è ancora pronta** quando l'utente riscrive: entrano nel contesto gli ultimi 6 messaggi, così come sono, dentro lo stesso tetto.

### Fine del mese

Quando tutte le sessioni di un mese concluso sono elaborate, Claude ne condensa le schede in una del mese
e può proporre osservazioni. Le schede delle sessioni restano.

### Cambiare idea

Il ricordo nuovo riceve `valid_from`; il vecchio riceve `valid_to` e `replaced_by`. Nel contesto entrano solo quelli
validi; la ricerca può includere anche i superati, segnalati come tali.

### Dimenticare

1. Claude cerca ciò che riguarda la richiesta e passa i percorsi esatti. Se è ambigua, chiede.
2. Gli elementi spariscono subito da contesto e ricerca, e arriva il riepilogo con Rollback (2 minuti).
3. Scaduto il tempo, si eliminano dal file ricordi, versioni precedenti, voci d'origine e indice. All'avvio si
   completano le eliminazioni rimaste a metà.
4. Le schede che usavano quelle voci si eliminano e si riscrivono da ciò che resta. È l'unico caso in cui una scheda
   cambia.
5. Si cancella la sessione dell'SDK in corso e si rifà la copia di sicurezza.

Limiti da dire all'utente: i messaggi restano nella chat di Telegram, e un accenno che la ricerca non trova può
restare nel diario.

## Come si usa

La memoria è un modulo di Colf come spese e Pillars.

| Strumento | Cosa fa |
|---|---|
| `memoria_elenca(percorso)` | contenuto di una cartella virtuale, con titoli brevi |
| `memoria_leggi(percorso, da?)` | un ricordo, una scheda o un tratto di messaggi |
| `memoria_cerca(testo, dal?, al?, dove?)` | risultati con percorso, data e frammento |
| `registra`, campo `ricordi` | aggiunge, sostituisce o dimentica, con riepilogo e Rollback |

```
colf://memoria/
├── ricordi/{decisioni,preferenze,fatti,osservazioni}/<id>
├── mesi/2026-12
└── sessioni/2026-12/<id>            scheda
    └── messaggi                     parole esatte, a tratti
```

Dalla scheda si arriva ai messaggi con un solo passaggio.

`/ricordi` crea al momento un file HTML e lo manda su Telegram: ricordi per tipo, con data, origine e versioni
precedenti. I testi sono sempre con escape. Il file temporaneo si elimina dopo l'invio.

I ricordi estratti da Colf si salvano **in silenzio**. Quelli chiesti con "ricordati che…" hanno il riepilogo, come ogni
scrittura.

## Ricerca

Si parte dalla sola ricerca per parole (FTS5, BM25). In una prova su SQLite "cena" non trova "cene", né con l'indice
normale né con quello a gruppi di tre lettere. Cercando `cen*` la trova. Quindi, per le parole di almeno 4 lettere,
si toglie l'ultima e si cerca il prefisso; le parole comuni si scartano. **[scelta mia]**

Gli embedding **non** sono nella prima versione. Si aggiungono solo se le valutazioni mostrano che mancano
risultati per sinonimi ("ristoranti" e "cene") e se il picco di RAM sul VPS resta sotto il tetto.

## Dati e sicurezza

- File leggibile solo dall'utente di servizio (600), percorso in `MEMORY_DB_PATH`.
- Ogni modifica è una transazione. La cancellazione sovrascrive i dati (`secure_delete`) e svuota il WAL.
- Una copia di sicurezza al giorno, una sola, sullo stesso disco **[scelta mia]**. Protegge da un file rovinato, non
  dalla perdita del VPS: una copia altrove è una decisione da prendere a parte.
- Il testo del diario non finisce nei log.
- `chat-log.jsonl` e il suo codice si tolgono: il diario li sostituisce. Il vecchio file si elimina a mano dopo il
  rilascio.

## Come si misura

**Test automatici**, senza rete, con un finto `ask`: validità nel tempo, controllo delle origini, interruzione e ripresa,
tetto del contesto con 57.669 messaggi, Rollback, e dopo "dimentica" nessuna traccia del testo nei byte del file.

**Valutazioni**, lanciate a mano con Claude vero, su dati finti pubblicabili: circa 30 sessioni in italiano
distribuite su tre mesi e 40 domande con risposta nota.

| Cosa | Obiettivo iniziale **[scelta mia]** |
|---|---|
| il ricordo giusto è tra quelli trovati | almeno 90% |
| risposta corretta | almeno 85% |
| decisione cambiata: usa quella valida | almeno 95% |
| risposta che non c'è: lo ammette | almeno 95% |
| ricordi mai detti dall'utente | 0 |

Lo stesso confronto si fa senza memoria, per mostrare quanto serve.

**Sul VPS**, prima del rilascio: picco di RAM di bot e CLI insieme durante una risposta e durante un'estrazione.

## Ordine di costruzione

1. Libreria: diario, ricordi, ricerca, dimenticare.
2. Modulo in Colf: scrittura del diario, strumenti, "ricordati che…", `/ricordi`.
3. Schede ed estrazione a fine sessione, contesto automatico.
4. Schede del mese e osservazioni.
5. Valutazioni e misure sul VPS, poi la decisione sugli embedding.

Le valutazioni si preparano insieme al passo 3, per regolare i prompt sui numeri.

## Lasciato a chi costruisce

Nomi di classi e file, testo dei prompt, forma dell'HTML, elenco delle parole comuni, modello ed effort per
l'estrazione (si parte da quelli della chat, in `config/chat.toml`).

Da verificare presto: che interrompere una richiesta fermi davvero il processo della CLI.

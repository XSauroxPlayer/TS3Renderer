# Registratore (TS3Rec.asi)

Plugin ASI per TS3W.exe 1.67 (timbro PE `0x52D872DA`). Registra, per ogni oggetto animato che il gioco disegna e per
ogni fotogramma di disegno, le matrici finali di tutte le ossa: la posa vista a schermo, dopo clip, mixer, IK e
interpolazione fra fotogrammi di simulazione.

## Uso
1. `powershell -ExecutionPolicy Bypass -File tools\build-recorder.ps1`: compila e prova fuori dal gioco
   (`SELFTEST PASS`).
2. `powershell -ExecutionPolicy Bypass -File tools\build-probe.ps1`: compila il mod sonda (`src\TS3RendererProbe`) in
   `out\TS3RendererProbe.package`.
3. `tools\install-recorder.ps1` copia `out\TS3Rec.asi` in `Game\Bin` e il pacchetto della sonda in
   `Mods\Packages\TS3Renderer` (`-Remove` toglie entrambi). Rifiuta se il gioco gira.
4. A gioco aperto, dalla console (Ctrl+Maiusc+C, non serve `testingcheatsenabled`):
   - `ts3r_rec [secondi] [etichetta]` (predefinito 10 s): avvia la registrazione e vi scrive il **manifesto**, cioè una
     `MARK` `obj <ObjectId> <x y z> <avanti x y z> <classe> <nome>` per ogni Sim e per ogni oggetto entro 20 m dal Sim
     attivo, più `clock simticks=<n>`. Ogni Sim ha anche una `MARK` `outfit <ObjectId> <età|sesso|specie>
     <MorphWeightA..D> parts <CASP>,… blends <FACE>=<quantità>,…` (float come bit esadecimali): la forma del corpo,
     che `engine/bodyshape.py` ricostruisce (non ancora provata in gioco);
   - `ts3r_mark <testo>` aggiunge una `MARK` (con l'ora di simulazione), ad esempio prima di avviare un'interazione;
   - `ts3r_stop` ferma prima del tempo;
   - `ts3r_scene sit|computer|carry|fridge|hug|child|dog|puppy|cat [secondi]` avvia una scena d'oro sul Sim attivo e la registra
     con i suoi oggetti tracciati. Per `sit` i secondi sono il limite per arrivare seduto: la scena ferma da sola la
     registrazione 6 s dopo aver chiesto di alzarsi. `child` crea un bambino nella famiglia del Sim attivo, accanto
     a lui, e il Sim gli dà un abbraccio amichevole (clip `a2c_`): dopo si esce senza salvare. `dog`, `puppy` e `cat` creano
     allo stesso modo un cane adulto, un cucciolo o un gatto adulto (`Sim.MakePet` del gioco, nella famiglia del lotto)
     e il Sim lo accarezza a terra (`Pet On Floor Auto Accept`): un Sim e un animale nello stesso clip, per le varianti
     d'età degli animali.
   La sonda non scrive file da sé (gli script non possono): usa i file di esportazione del gioco
   (`Simulator.CreateExportFile`), `Documents\Electronic Arts\The Sims 3\TS3RecCmd_*__Export_*.xml`, che il
   registratore legge ogni 100 ms, cancella ed esegue in ordine di nome (`<Cmd>record|mark|stop …</Cmd>`). Le `MARK`
   arrivano quindi con un ritardo fino a circa 100 ms.

   In alternativa, senza sonda, scrivere `<secondi> [etichetta]` in
   `Documents\Electronic Arts\The Sims 3\TS3Rec\record.txt`. Il registratore lo cancella e registra in
   `<cartella>\<data-ora>_<etichetta>.ts3rec` (cartella: la prima riga di `TS3Rec\output.txt`, che `install-recorder.ps1` fa
   puntare a `out\recs` del repository perché le registrazioni, 100-250 MB l'una, non riempiano il disco dei Documenti;
   senza il file, `TS3Rec`); `stop.txt` nella stessa cartella ferma prima. Registro: `TS3Rec\TS3Rec.log`
   (ogni 30 s il numero di chiamate dei due agganci).
4. `python tools\ts3rec.py <file>` riassume la registrazione per oggetto.

## In background (`tools/bgrun.py`)
Per registrare mentre qualcuno usa il PC: con `background.txt` nella cartella `TS3Rec` all'avvio, il registratore
(`native/recorder/background.cpp`) tiene la finestra del gioco dietro le altre e non la attiva mai (anche le chiamate
del gioco e degli altri ASI a `SetForegroundWindow`, `SetFocus`, `ShowWindow`... sono rese innocue), il mouse e la
tastiera veri non arrivano al gioco (`ClipCursor`, `SetCursorPos`, `SetCapture` non fanno nulla; `GetCursorPos`,
`GetKeyState`... rispondono con lo stato del test), e l'input del test arriva da `TS3Rec\input.txt` come messaggi
alla finestra (`click x y`, `key vk`, `text ...`, `shot nome`, `quit`). Le coordinate sono pixel del back buffer,
come negli screenshot, che il registratore prende da `IDirect3DDevice9::Present` anche a finestra coperta. Se una
finestra del gioco prendesse comunque il primo piano, il registratore lo restituisce e chiude il gioco.

```
python tools/bgrun.py start            # avvio (via game-agent.ps1 di TS3PlayTestingTools, elevato), audio muto
python tools/bgrun.py shot menu        # out\bg\menu.png
python tools/bgrun.py send "click 1712 950"                   # il salvataggio nel menu principale
python tools/bgrun.py console "ts3r_rec 6 prova"              # Ctrl+Maiusc+C, la riga, Invio
python tools/bgrun.py stop             # chiude senza salvare, rimette Options.ini
```

`start` rende muto il gioco in `Options.ini` (copia in `out\bg`), `stop` la rimette. Il selftest
(`tools\build-recorder.ps1`) prova tutto questo con una finestra Direct3D 9 sua.

Prova del 2026-12-14 (salvataggio `pkmn`): menu, caricamento, console e registrazione funzionano con il PC in uso.
In modalità vivi l'interfaccia (HUD, console) non viene disegnata nel back buffer, ma riceve l'input: i comandi
della console vanno a buon fine anche alla cieca. La sonda scrive ogni 5 s per 2 minuti dopo il caricamento
`TS3RendererProbe_Info_*.xml` con lo stato (`loading False ... paused False live True modal none`): è il modo di
sapere a che punto è il gioco senza HUD. Il perché dell'HUD invisibile non è ancora chiaro (la schermata di
caricamento si chiude, il gioco non è in pausa).

## Dove si aggancia (letto in Ghidra, `all.c` di `TheSims3AspirationSystem/out/tmp/native_ik`)
- **`FUN_00940b10` (RVA 0x540B10), aggiornamento della posa di un oggetto lato disegno.**
  `int __cdecl(uint simFrame, int* cur, int* prev, float interp, ISceneObject* obj)`. È chiamata da
  `FUN_006938d0`, dentro il ciclo dei messaggi FrameDB (`FUN_00693b90`, opzioni "Show FrameDB updates" e
  "Frame Interpolation"). Alloca una `Animation/RigPose`, valuta l'albero di pose (`PoseEvalNode`) per i fotogrammi
  `simFrame` e `simFrame+1` e li fonde con pesi `1-interp` e `interp`, poi chiama `FUN_00573430`.
  - `obj->vt[3](0x17F1D88)` restituisce un componente senza contare riferimenti (il gioco non lo rilascia). Nel
    componente, `+0x80..+0xBC` è la matrice 4x4 del mondo dell'oggetto (la stessa `obj+0x80` della spec dell'IK).
- **`FUN_00573430` (RVA 0x173430), `RenderState::BuildWorldMatrices(RigPose*)`, `__thiscall`.**
  `renderState+0x20` è il `RigResource`, `renderState+0x28` è il buffer "Animation/RenderState/WorldMatrices",
  0x40 byte per osso. Lo riempie `FUN_00574560(rigPose, out)`: per ogni osso, se il genitore (`FUN_005757b0`, campo
  `+0x58` della voce dell'osso) è -1 copia la trasformazione locale, altrimenti `out[i] = out[genitore] * locale`.
  Quindi le matrici sono **nello spazio del modello**; il mondo è `world * model`.
  Altri chiamanti: `FUN_0093fc60` (dentro lo stesso aggiornamento) e `FUN_00d59d50` (percorso diverso, registrato
  con `obj = 0`).
- **Rig:** le voci delle ossa stanno nel vettore `rig+0x28` (inizio `+0x2C`, fine `+0x30`), 0x70 byte ciascuna;
  `rigPose+0x52` è il numero di ossa. `Rig::BoneIndexByHash` (0x175C80) cerca in una mappa a `rig+0x14` e legge
  l'indice al nodo `+0x50`. Dove stia l'hash del nome dentro la voce da 0x70 non è ancora noto: il registratore
  salva le voci intere (blocco `RIG `) e lo si trova offline confrontando con gli hash FNV-1 32 dei nomi del `_RIG`.
- **Identità:** `BindIkTargets` (`FUN_005695a0`) legge l'id a 64 bit di un oggetto a `+0x08/+0x0C`. Il registratore
  salva quei due campi sia dell'oggetto sia del componente, e i primi byte di entrambi (blocco `OBJ `), per
  confrontarli con gli `ObjectGuid` del lato script.

## Formato `.ts3rec`
Definito in `native/recorder/Recorder.h`, letto da `tools/ts3rec.py`: intestazione, poi blocchi
`{tag, dimensione, dati}`.
- `POSE`: tempo (QPC), thread, `simFrame` e `interp` dell'aggiornamento che la contiene, oggetto, id, componente,
  matrice del mondo, render state, rig, numero di ossa, poi le matrici 4x4 di tutte le ossa.
- `RIG `: una volta per rig, i primi 0x40 byte, tutte le voci delle ossa e (versione 2) i nomi: per osso un byte di
  lunghezza e i caratteri, letti dall'intervallo `[+0x40, +0x44)` della voce.
- `OBJ `: una volta per oggetto, 0x100 byte dell'oggetto e 0x300 del componente.
- `MARK`: inizio e fine della registrazione, e i comandi `mark` della sonda (manifesto compreso).
- `TREE` (versione 3): per ogni aggiornamento di un oggetto tracciato, `simFrame`, `interp`, indice
  dell'aggiornamento e i byte grezzi dei due record FrameDB (`cur`, `prev`) con l'albero di pose serializzato.
- `NODE` (versione 3): per ogni valutazione di un nodo dell'albero dentro un aggiornamento tracciato, scritto al
  ritorno: ordine di ingresso e profondità, vtable, contesto (0x60 byte), memoria del nodo prima della chiamata
  (0x400 byte), testa e coda della posa, e LOCAL di tutte le ossa dopo la chiamata.
- Nella versione 3 `POSE` porta anche l'indice dell'aggiornamento tracciato che l'ha prodotta.
- Versione 4, `NODE`: il contesto è di 0x200 byte ed è scritto due volte (prima e dopo la chiamata: i nodi IK e
  sguardo vi leggono lo stato dell'aggiornamento precedente e vi scrivono il nuovo); in coda la tabella dei
  bersagli IK della posa dopo la chiamata, compatta (per catena: indirizzo, peso totale, gruppi; per gruppo i
  0x300 byte grezzi e i bersagli da 0x40 byte). L'intestazione porta l'indice del buffer additivo in uso.
- `ADD ` (versione 4): il buffer additivo del contesto (`+0x4C`, 0x30 byte per osso), scritto quando indirizzo,
  dimensione o contenuto sono nuovi.
- `TGT ` (versione 4; dalla 5 anche il riquadro dell'oggetto, `comp+0x50`: minimo e massimo, 4 float ciascuno): per ogni oggetto a cui punta un bersaglio IK o lo sguardo, quello che rispondono le stesse
  chiamate del gioco subito dopo il nodo: componente dell'oggetto (`ctx+0x48`, `vt[0](id)`), la sua matrice mondo
  e, per un altro oggetto con slot, la matrice dello slot (`comp->vt[0x2C](slot, out)`).
- `GLOB` (versione 4): una volta per registrazione, le regioni dell'eseguibile con i parametri dei nodi
  (`0x1150280..0x1150640`, `0x11CE7F0..0x11CE810`).
- `FRAM` (versione 6): ogni volta che la simulazione chiude un fotogramma (`FUN_0076c960`, lo scrittore del
  messaggio FrameDB): tempo, thread, numero del fotogramma (lo stesso `simFrame` degli alberi) e tempo di
  simulazione.
- `JAZZ` (versione 6): ogni richiesta Jazz degli script, cioè i 17 capi nativi di `ScriptCore.SACS` elencati in
  `kJazzCalls` (acquisizione e rilascio del driver, attori, parametri, `EnterState`, `RequestState`, pausa, rig):
  nome, argomenti così come sono sullo stack, stringhe (vuote nelle registrazioni fatte prima del 2 dicembre 2026, a parità di formato: il registratore cercava la
  lunghezza a +8 e i caratteri a +0xC, ma le stringhe del gioco non hanno la parola di sincronizzazione e tengono la
  lunghezza a +4 e i caratteri a +8, come le leggono gli slot 0x5C e 0x58 dell'host SACS), risultato, tempo e ultimo fotogramma chiuso all'ingresso e
  al ritorno (una chiamata può aspettare la simulazione). `AcquireDriver` cede il controllo e non rende l'handle in
  `eax`: l'handle si riconosce dal primo `SetActor` che segue.
- `ANIM` (versione 7): ogni richiesta che arriva alle tracce d'animazione di un oggetto. Tre vengono dalla
  componente d'animazione (`play` `0x93EBB0` con priorità, controllore, modo 0 = in coda, 1 = prossimo, 2 = subito,
  sfumatura d'ingresso e d'uscita in secondi, sincronia e tenuta della posa; `stop_track` `0x93CA40`; `stop_all`
  `0x93CA90`) e quattro dalla sequenza di una traccia (`seq_queue` `0x567070`, `seq_next` `0x567C40`, `seq_now`
  `0x567DB0`, `seq_stop` `0x567AC0`). Con gli argomenti ci sono il controllore, la sua vtable, se è un
  `ClipController` (vtable `0xFC2BB0`) la chiave del clip e i suoi tempi (0x30 byte da `+0x5D0`; per un controllore
  a velocità, vtable `0xFC3140`, quelli del `ClipController` che avvolge a `+0x2C`, e la velocità, `+0x30`, nei byte
  grezzi a `+0x7C`, liberi in entrambi i casi: dal 4 dicembre 2026, stesso formato), e 0x80 byte
  grezzi: per la componente i suoi primi 0x30, i primi 0x40 dell'oggetto proprietario (l'ObjectId è a `+8`) e il
  gestore delle tracce; per la sequenza i suoi 0x70 byte (priorità a `+0x68`).
- `STEP` (versione 7): ogni passo d'animazione di una componente (`FUN_0093ee60`): componente, proprietario, `dt`.
  Quasi sempre 1/30 s; un fotogramma può averne più d'uno.
- `JINT` (versione 8): le chiamate dentro il driver Jazz, scritte al ritorno. L'attore (la vista che il driver ha di
  un oggetto) aspetta in uno stato a `+0x6C`: 0 libero, 1 clip in coda, 2 iniziato, 3 iniziato e interrompibile,
  7 quasi finito. Tipi: `set_state` (`FUN_008019d0`: stato chiesto, esito), `driver` (`FUN_008040d0`, il suo
  aggiornamento: voci in attesa, flag a `+0x144`), `actor` (`FUN_00803500`, il turno di un attore: la dword a `+0x70`
  prima e dopo, con `+0x72` «verso un arrivo da un ciclo» e `+0x73` «entrato in un ciclo senza aver suonato»; 0 nei
  file di prima del 9 dicembre), e ciò che un
  clip dice all'osservatore dell'attore: `started` (`0x805120`, primo aggiornamento), `progress` (`0x805250`, a ogni
  aggiornamento negli ultimi 35 fotogrammi) ed `ended` (`0x805D70`). Ogni voce porta lo stato d'attesa prima e
  dopo, gli hash dei nomi degli stati corrente, di ciclo, prossimo e di arrivo dell'attore e, per l'osservatore,
  l'id del controllore, i byte della notifica, l'id del clip atteso, il tempo e la durata del clip.
  `python tools/jazzinside.py <file> <ObjectId>` le elenca in ordine di tempo con i play dell'oggetto.

  Che cosa se ne ricava (scena `sit`): il clip avvisa, l'attore passa a 7 e poi a 0 e il driver è messo in
  agenda; al tick dopo l'attore fa il suo turno e avanza di stato. Uno stato senza clip da aspettare costa lo
  stesso un turno, e più turni possono stare nello stesso tick. Quando il grafo di uno stato chiede un clip non
  ancora caricato, la voce resta in attesa (`pending 1`, «SACS/DecisionGraph/pending») e il play esce al tick in
  cui il caricamento è finito: di solito il successivo. Lo stesso clip, la seconda volta, non aspetta.
  Le regole intere sono in `docs/jazz.md`; `python tools/jazzwalk.py` le confronta con questi record.

Tracciamento: il comando `trace <ObjectId esadecimale>` (o `trace *`) vale fino alla fine della registrazione. La
sonda lo manda da sola per il Sim attivo a ogni `ts3r_rec` / `ts3r_clips`. Il registratore aggancia la valutazione
di tutte le 19 classi di nodo (`kRvaNodeEvaluate`); un Sim tracciato costa circa 15 MB al secondo.
`python tools/trees.py <rec> [primo] [quanti]` stampa gli alberi; struttura e campi in `docs/albero-pose.md`.

## Prova in gioco F0 (2026-12-01, salvataggio `pkmn`, 5 s a velocità 2)
Registrazione: 1205 pose, 2 rig, 4 oggetti, 15 MB. Gli agganci scattano circa 7400 volte ogni 30 s (circa 60 al
secondo per oggetto). Verificato con `tools/f0_check.py`:
- **Nomi delle ossa:** l'hash FNV-1 32 del nome in minuscolo sta a **`+0x5C`** della voce da 0x70 (23 nomi su 23
  trovati). Il rig dei Sim adulti ha 257 ossa ed è condiviso da tutti e tre i Sim (stesso puntatore); un secondo
  oggetto ha un rig da 15 ossa.
- **Convenzione:** matrici a righe alla DirectX, traslazione nella riga 3, asse Y in alto, metri. Posa a metà
  registrazione di un Sim in piedi: bacino a 1,12 m, testa a 1,67 m, mani a 0,90 m ai fianchi, piedi a 0,11 m.
  La matrice del mondo ha la traslazione in riga 3 (coordinate del lotto, circa 833, 16, 1715), quindi
  `osso_nel_mondo = matrice_osso @ mondo` (vettori riga).
- **Identità: ancora aperta.** `+0x08/+0x0C` non è l'`ObjectGuid`: due Sim diversi hanno lo stesso valore
  `0xD43300F4_00000000` e uno ha 0. Serve il mod sonda (F1) per legare il puntatore dell'oggetto all'id dello script.

## Identità degli oggetti (F1)
L'oggetto nativo tiene l'`ObjectId` dello script a `obj+0x10` (anche a `comp+0x10`): verificato nella prova in
gioco del 2026-12-01 (registrazione `20261201-141920_f1`) su tre Sim e un computer, e presente anche nell'oggetto
fuori dal manifesto. Il registratore salva già quei byte, quindi `identify()` in `tools/ts3rec.py` lega ogni oggetto
nativo al manifesto per id; solo se l'id manca usa l'oggetto del manifesto più vicino alla prima posizione registrata,
entro 30 cm. `id_offsets()` resta per ricontrollare lo scostamento dopo una patch del gioco.

Prova del 2026-12-01: `ts3r_rec 6 f1` dalla console ha scritto il comando, il registratore ha registrato 6 s
(1441 pose, 5 oggetti), il manifesto aveva 62 oggetti e i nomi delle ossa sono arrivati dalle stringhe native.
Misura di controllo: la mano destra di Samuel Oak seduto al computer sta a 11-13 cm dall'osso `_bind_0_mouse`.

Se un comando della sonda fallisce, la sonda mostra una notifica e scrive `TS3RendererProbe_Error_*.xml` nella cartella
dei documenti di The Sims 3: la console del gioco ingoia le eccezioni senza dire nulla. All'avvio del mondo la sonda
scrive `TS3RendererProbe_Info_*.xml` ("commands registered"): se manca, il pacchetto non è stato caricato.

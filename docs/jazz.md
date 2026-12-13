# Il driver Jazz: quando escono i play (F3)

`engine/driver.py` rifà il driver delle macchine a stati Jazz (StateMachineDriver di TS3W.exe 1.67, VA = RVA +
0x400000): dati la macchina (`engine/jazz.py`), le chiamate degli script e le tracce dell'attore
(`engine/sequence.py`), dice in che tick esce ogni play, con quale clip, in che modo e con quale richiesta. Letto in
Ghidra (`all.c` di `TheSims3AspirationSystem/out/tmp/native_ik`) e nel disassemblato, verificato sui record interni
del registratore (formato 8, `docs/registratore.md`).

## Il tick

In un tick, su un solo thread: il gestore aggiorna i driver in agenda (`Driver.tick`, `FUN_007fd0c0` →
`FUN_007fd000`), poi il passo di animazione (le tracce; i clip avvisano l'osservatore dell'attore), poi gli script
(`set_param`, `enter_state`, `request_state`).

- **Agenda** (`FUN_007fcf80`): un driver chiesto mentre si aggiorna si riaggiorna nello stesso tick (fino a 10
  aggiornamenti); chiesto «subito» dal ciclo del gestore, o da fuori, va al tick dopo. L'agenda è una lista del
  gestore (+0x1C) a cui il driver si accoda una volta sola; al tick dopo `FUN_007fd0c0` la copia (+0x2C), la svuota
  e aggiorna i driver in quell'ordine. Così un driver messo in agenda durante l'aggiornamento di un altro gira al
  tick dopo: nell'abbraccio l'idle di A libera col suo ponte la y del sociale al 3706, e il sociale gira al 3707. Il flag del driver +0x146 non
  torna mai a 0, quindi ogni `FUN_007ffd90` lo rimette in agenda.
- **Aggiornamento** (`FUN_008040d0`): se il flag +0x147 è acceso lo spegne e rimanda al tick dopo; se non c'è lavoro
  in attesa e il contesto ha tutte le risorse caricate dà un turno a ogni attore col flag +0x0C; altrimenti si
  rimette in agenda per il tick dopo. In fondo, se c'è lavoro in attesa e le risorse ci sono, lo esegue
  (`FUN_00802530`).
- **Turno** (`FUN_00803500`): l'attore entra nello stato prossimo (+0x1C → +0x10), e ogni ingresso rimette in agenda
  il driver; entrando nello stato d'arrivo la richiesta è compiuta (`FUN_00802870`: passa alla successiva in coda,
  o nessuna); entrando in uno stato loop senza arrivo l'attore vi resta (+0x18) e il driver si rimanda di un tick
  (+0x147). Poi gira il grafo dello stato; se il grafo non ha scelto lo stato prossimo, il prossimo è il primo passo
  del percorso verso l'arrivo, o verso lo stato loop.

## Quando l'attore può muoversi

L'attore aspetta a +0x6C: 0 libero, 1 clip chiesto, 2 iniziato, 3 iniziato e interrompibile, 7 quasi finito, −1
interrotto, 4 in uno stato JOIN ad aspettare gli altri, 5 ad aspettare il suo ponte, 6 in pausa (`Pause`/`Continue`,
non visto). Si muove solo da libero o interrotto (`FUN_00801e30`); una richiesta col flag 2 (interrompi) interrompe
l'attesa e marca l'oggetto: il suo prossimo play taglia ciò che suona. In uno stato loop senza arrivo aspetta finché
alla traccia restano più di 60 fotogrammi (`FUN_00800150`).

L'osservatore ha «clip in sospeso» (`FUN_00804fb0`) se nella sua lista c'è il clip atteso, o un clip suonato
sull'oggetto dell'attore stesso alla priorità della macchina (byte +0xD dell'elemento, scritto da `FUN_007f6360`):
finché il clip vecchio del Sim resta in lista, i suoi avvisi possono portare l'attore a 7 e poi a libero anche
senza clip atteso, e così rimetterlo in agenda (frigo, 3984: è il turno bloccato di 3986).

L'osservatore dell'attore (vtable 0x1021380) tiene il clip atteso (+0x14), se aspetta la fine (+0x1C, il flag 0x40
della richiesta) e la lista dei clip; il ClipController (`FUN_00569250`) lo avvisa:

- `started` (0x805120), prima del primo avanzamento: 2, 3 se il clip è interrompibile (e, se aspetta la fine,
  subito libero), libero se non aspetta la fine e l'attore ha un arrivo;
- `progress` (0x805250), a ogni aggiornamento salvo per un clip che finisce e ha ancora più di 35 fotogrammi del
  giro: quando al clip atteso resta meno di 16 fotogrammi (35 se non aspetta la fine; 0 per un clip che sposta
  l'oggetto, bit 1 dei flag a +0x1C della risorsa, se la macchina non ha il flag 4) l'attore passa a 7 e poi a
  libero; senza clip atteso lo rifà a ogni aggiornamento, e ogni volta rimette in agenda il driver. Il 7 vuole che
  sia scattato l'ultimo evento necessario del clip in questo giro (flag 4 dell'evento, `FUN_005801e0`; gli eventi
  scattano in `FUN_00568de0` quando il tempo del clip li passa, e tutti quando il clip finisce): un clip con un
  evento sull'ultimo fotogramma tiene l'attore fino in fondo (`a_idleBlend_16frames_x`, evento
  «adding_so_animaiton_can_play_till_the_end_frame»);
- `ended` (0x805A10): toglie il clip dalla lista; se era l'atteso, l'attore è libero. L'osservatore smette di
  ascoltare (`0x565DF0` avvisa una volta sola, e `progress`, 0x568AB0, avvisa solo chi ascolta ancora): un clip
  finito che resta in traccia non dice più niente. Un clip di 0 fotogrammi messo «subito» e subito sostituito da
  uno Stop resta la sorgente della dissolvenza per 0,1 s (`a_expressions_smile4_x`, istanza 2F9BFB3865EDC7D8, a
  46692 in `20261204-102424_hug`).

**Eventi del clip** (`engine/clip.py`, `last_needed_event`): il blocco `=CE=` della risorsa (u32 versione, numero,
dimensione, 4) ha gli eventi uno dopo l'altro, allineati a 4: u16 tipo, u16 0xC1E4, u32 id, f32 tempo, f32 −1, f32
−1, u32 flag, poi un nome e ciò che il tipo aggiunge (tipo 3 suono, 4 script, 5 effetto). Il gioco tiene tempo e
flag a +0x10 e +0x1C dei suoi oggetti evento. Nella risorsa non sono in ordine di tempo
(`a2o_fridge_takeFoodOut_iceCreamCarton_x`: 0,5, 1,13, 2,1, poi 1,63 necessario...), ma il gioco li fa scattare in
ordine di tempo: con l'ordine della risorsa l'attore del frigo a 4057 aspetterebbe ancora 2,1. Conta quindi il
tempo più alto tra gli eventi necessari. Un sesto dei clip ne ha.

Liberare l'attore (`FUN_008019d0` con 0) dimentica il clip atteso e rimette in agenda il driver: il turno arriva al
tick dopo. Le soglie sono prodotti float32 (16 × 1/30), confrontati con il resto del giro in float32.

## Percorsi

`paths` (`FUN_007fc080`): tutti i percorsi lungo le transizioni, in profondità e nell'ordine delle transizioni,
senza ripassare da uno stato; un percorso finisce dove tocca l'arrivo. Gli stati pubblici si attraversano nei modi 0
e 1, quelli espliciti solo se privati (modo 1) o nel modo 0; il modo 2 (dentro un loop) non attraversa né gli uni né
gli altri. Fuori dal modo 2 si preferiscono i percorsi senza stati pubblici prima dell'arrivo. Tra più percorsi la
scelta è a caso; col flag 4 della richiesta a caso tra i più corti (`FUN_007fc3d0`). Uno stato loop che non arriva
a nulla resta dov'è (e così ripete il suo grafo).

Flag degli stati come li tiene il driver (`FUN_007fd650`): +0x4F pubblico (PUBLIC, ENTRY, EXIT, LOOP, ONE_SHOT,
ONE_SHOT_HOLD), +0x50 loop, +0x53 one-shot (raggiunto, l'attore torna all'ultimo stato pubblico +0x28), +0x4E
esplicito, +0x4C sincronizzato, +0x4D JOIN; JOIN toglie il pubblico, il one-shot e il sincronizzato.

## Richieste degli script

- `EnterState` (`FUN_00802950`): lo stato diventa arrivo e prossimo.
- `RequestState` (`FUN_008029e0`): se l'attore ha già un arrivo la richiesta va in coda; altrimenti diventa l'arrivo
  e il primo passo del percorso è fissato subito. Flag: 1 svuota la coda e lascia l'arrivo corrente, 2 interrompe,
  4 percorso più corto, 0x40 aspetta la fine dei clip, 0x800 interrompe se l'attore sta aspettando, 0x200 fa girare
  il driver subito (non visto), i bit da 12 in su danno la priorità (non visti). 0x20 mette l'attore in attesa 5
  (salvo che sia già a 4) finché un ponte non lo libera (`FUN_00802690`).
- Gli ultimi due argomenti di `RequestState` sono un ponte: un altro driver e un suo attore. La richiesta lascia
  sull'attore che chiede (+0x58, `FUN_00801150`) un oggetto che, quando quell'attore è nello stato chiesto
  (`FUN_00800640` → 0x769320, al turno in cui ci entra o subito se c'è già), libera l'attore dell'altro driver
  (0x7691E0 → `FUN_00801bd0`): se aspetta a 5 torna libero e in agenda; se non aspetta ancora, la sua prima richiesta
  in coda col flag 0x20 lo perde. In uno stato one-shot il ponte passa allo stato pubblico a cui l'attore torna.
  Nell'abbraccio il driver degli idle di Pablo chiede A0482D0D (flag 0x845) con ponte verso y del sociale: y parte
  solo quando Pablo ha lasciato l'idle (3706).
- Una richiesta per lo stato in cui l'attore già è (senza 0x100) non cambia l'arrivo: tiene il ponte, lo avvisa e
  precarica.
- Ogni `RequestState` precarica i clip dei grafi di tutti gli stati di tutti i percorsi dallo stato corrente
  all'arrivo (`FUN_00802190`, che per ogni stato chiama il caricamento di ogni nodo del grafo, `FUN_007f3f30`): un
  attore senza stato corrente non precarica nulla. Il precarico (`FUN_007f7e30`) finisce in una mappa del contesto
  (+0xA8) diversa da quella dei caricamenti dei `Play` (+0x64, `FUN_007f7ef0`), e solo quest'ultima ferma i turni
  (`FUN_007f3f90`): un turno non aspetta un precarico, ma un `Play` del suo clip aspetta che finisca (trasporto,
  4132: il precarico di `a_idle_JazzUtility` dura due tick, il turno di 4133 entra nello stato e il play esce a
  4134). Un clip precaricato per tempo esce col turno.

## Il grafo dello stato

Le radici del grafo sono la lista `parents` del blocco S_DG. I nodi si eseguono in ampiezza (`FUN_007f4b50` li prende dal davanti di una coda all'attore +0x7C, e ciò a cui un nodo porta va in fondo): `Play` chiede il clip,
`Stop` azzera la traccia, `Rand` sceglie un esito (a caso), `SoPn` segue il caso col valore del parametro, `SNSN`
fissa lo stato prossimo, `AcOp` (operazione 1) accende o spegne lo specchio dell'attore. Al primo `Play` il cui clip non è caricato il resto del
grafo va in attesa (+0x11C, «SACS/DecisionGraph/pending») e riparte all'aggiornamento in cui il caricamento è finito;
il clip resta poi caricato. Un clip che il gioco tiene già in memoria non fa attendere: il grafo prosegue nello
stesso giro. Dedotto dalle registrazioni, non letto: quando un `Play` va in attesa, cominciano a caricarsi anche i
clip dei `Play` già in coda dietro di lui. Le dieci interazioni sincronizzate registrate (abbracci, bambino, cane,
gatto: i `Play` paralleli di x e y, modo 2) partono tutte con i due clip nello stesso tick; caricando solo il primo,
con un tick di caricamento il secondo partirebbe un tick dopo e senza sincronia (`jazzwalk` lo copriva scegliendo
«0 tick» per il secondo). A fine grafo, uno stato pubblico che lascia l'attore libero rimette in agenda il driver
(`FUN_00801cf0`).

Dedotto dalle registrazioni, non letto: un `SNSN` non devia un attore che ha un arrivo (a 11758 il grafo di
55A506B4 sceglierebbe un altro stato, l'attore prosegue verso 22706EE3).

**Clip del play** (`FUN_007f83c0`, con i parametri del momento sia per suonare, `FUN_007f8b40`, sia per caricare,
`FUN_007f8cd0`): un nodo la cui istanza finisce in `0x02D5DF12` prende il nome del clip dal suo pattern, ogni
`{Nome}` sostituito dal parametro stringa Nome (`SetParamString`; un `?` finale lo rende facoltativo,
`FUN_00800d20`), e la chiave è `(CLIP, 0, FNV64 del nome senza il bit alto)`. Così la macchina degli idle
(E9A2077ED45629FF, stato C9FB4BDD, `{AnimationName}`) suona il clip che lo script ha scelto.

**Varianti d'età** (`FUN_007f83c0` prova fino a 5 chiavi di `FUN_007f5b30` finché il gioco non ha la risorsa,
`FUN_007f8120`): i parametri `x:Age`, `x:Species`, `y:Age`, `y:Species` (gli script li impostano con `SetParam`, i
valori sono FNV32 come `Elder` 3A256B2B) danno una maschera (`FUN_007f5a90`, poi la tabella di `FUN_00579b50` a
0x11506B8: adulto 0, anziano 6, …; un animale prende quella della sua specie, cucciolo o adulto). Due maschere vanno
nei due byte alti dell'istanza (x, o l'attore del nodo, in alto; y nel secondo) e, se una non è 0, accendono il bit
alto (`FUN_00579b90`, `FUN_00579bd0`). Gli attori x, y, z, w sono 050C5D67, 66, 65, 68 (FNV32 della lettera).

- **Clip di un attore:** contano i parametri di y per l'attore y, quelli di x per x, per ogni altro attore e per il
  clip di un oggetto (flag 0x2000). Si prova la variante dell'età, poi il clip adulto, e per un procione (06F93328,
  FNV32 di `Raccoon`) il gatto adulto.
- **Clip di due attori** (flag 0x800, o attore z o w): x in alto e y nel secondo byte. I tentativi: le due età, il
  compagno dell'attore del nodo adulto, il compagno all'età dell'attore del nodo, l'attore del nodo adulto, entrambi
  adulti. L'attore del nodo è x solo per l'attore x. Per z e w l'ultimo tentativo è con entrambi cavalli.
- **Nodo con pattern:** i due flag vengono dal nome. `<età>2<età>_`, con età di una o due lettere, indica due attori;
  `o_` indica un oggetto.
- Per il clip additivo valgono 0x1000 e 0x4000.

Sui circa 29.000 nodi Play delle macchine del gioco, 0x800 compare in 5.249 e 0x2000 in 929.

In `20261204-102424_hug` Samuel è anziano. Suona `e_idle_neutral_loop_3` (0xBB7F…, cioè 0xBD7F… ^ 6 nel byte alto) e
`a_soc_idle_neutral_handSwinging_x`, che una variante da anziano non ce l'ha. Non modellato: il secondo giro, con una
chiave base globale (`DAT_011ce800`).

**Stop** (0x7F6530): suona sulla traccia del nodo (`OWN_PRIORITY`) o della macchina il controllore d'azzeramento
(vtable 0xFC35B0: non avanza, ogni tempo vale 0, scrive il nodo 33E02B1D), con la sfumatura d'ingresso del nodo così
com'è e quella d'uscita −1. Va in coda solo col flag AT_END e un oggetto non marcato da un'interruzione; il segno
d'interruzione si azzera comunque (`FUN_007ffd50`). L'attesa dell'attore non cambia. Come un `Play` esce a fine
grafo: senza entrambi i flag 0x60 nel gruppo di sincronizzazione, schiavo se c'è già un master o se è per un altro
oggetto (qui senza la regola del flag 1 né del driver sincronizzato), master altrimenti; con entrambi nel gruppo in
sequenza (trasporto, 4121: i due play di `putDown` e poi lo `Stop` a 30000).

**Modo del play** (`FUN_007f8dc0`): in uno stato loop, senza arrivo da raggiungere, il clip va in coda solo col
flag AT_END del nodo; altrimenti subito se l'oggetto è marcato da un'interruzione, in coda con AT_END a meno che
ciò che la traccia suonerà per ultimo sia interrompibile (`FUN_0093ca00` → 0x566400), subito negli altri casi. Una
priorità senza traccia ne crea una (0x583DF0) e una traccia vuota non è interrompibile: un play AT_END va in coda
(e parte subito comunque; trasporto, 4134, `a_idle_JazzUtility` a 6000 in modo 0). Il play mette l'attore a 1 e fa
del clip quello atteso.

**Tenuta della posa** (`FUN_007f8dc0`): il clip tiene l'ultima posa se la macchina ha il flag 8 (il trasporto,
flag 0x9), se il nodo ha HOLD_POSE (0x8000), o sulla traccia 10000 di un Sim (`FUN_00571950`). Non modellato: un
play in uno stato JOIN (+0x4D) si ripete ed è interrompibile.

**Play per un altro attore** (scena del frigo): un nodo `Play` o `Stop` nomina il suo attore (+0x78); il grafo di x
suona così anche lo sportello (`Fridge`) e il cartone del gelato. Il clip va sulle tracce dell'oggetto legato a
quell'attore, e su quelle si guarda l'interrompibilità (`FUN_00581870` sull'oggetto del play, `FUN_0055e030`, poi
`FUN_0093ca00`); la richiesta prende lo specchio e il «è un Sim» di quell'attore. Il clip entra nella lista
dell'osservatore dell'attore che fa il turno, ma l'attesa (1) e il clip atteso cambiano solo per un play
sull'attore stesso: a 3949 gli avvisi di 0x3A1 (Sim) e 0x3A2 (sportello) arrivano entrambi all'osservatore di x,
che aspetta 0x3A1. Un nodo che nomina un attore non legato non suona nulla. Un oggetto riceve passi d'animazione
solo mentre anima (lo sportello da 3949 a 4084): fino al suo primo play la traccia può tenere l'ultimo clip di
prima, finito e non interrompibile, e allora il play va in coda.

**Sfumatura d'ingresso del play**: 0 nel nodo vale «non data» (−1); ma un play il cui nodo non ha entrambi i flag
0x20 e 0x40 passa per il gruppo di sincronizzazione (`FUN_007f3bd0`, poi `FUN_00582650`), e lì una sfumatura
d'ingresso negativa diventa 0. `FUN_007f3da0` è vero per l'attore stesso del grafo, quindi è il caso di tutti i play
visti: il gioco chiede 0,0 (`a2o_chairLiving_sit_breathe_loop_x` a 5185 nella registrazione del 2 dicembre).

**I play escono a fine grafo, in due gruppi.** `FUN_007f8dc0` non suona: mette il clip nel gruppo di
sincronizzazione del contesto (+0xCC, `SynchronizedControllerGroup`) o, se il nodo ha entrambi i flag 0x60, nel
gruppo in sequenza (+0xD0, `SequencedControllerGroup`). Quando la coda del grafo si svuota (anche perché il resto
va in attesa di un caricamento) `FUN_007f45e0` li suona: prima il gruppo di sincronizzazione (`FUN_00582760`), poi
quello in sequenza (`FUN_00582700`, ognuno col suo modo, senza master). Nel gruppo di sincronizzazione il primo
play che non è schiavo diventa il master (`FUN_00582650`; il contesto +0xD4 dice che c'è) e tutti i successivi
sono schiavi, aggiunti in coda (modo 0, `FUN_005825a0`). Schiavo è anche, in una macchina col flag 1 (+0x3C bit 0,
che hanno frigo, sit e viso ma non gli idle), ogni play per un altro attore; il flag 0x20 del nodo fa master se
non ce n'è ancora uno, 0x40 fa schiavo. Il master suona per primo con sé stesso come master e senza attesa; se è
partito subito (traccia vuota, o modo «subito»: `FUN_00567db0` rende sempre 1) gli schiavi partono «subito» senza
master, altrimenti vanno in coda col master e l'attesa. In una macchina col flag 1 l'attesa (1) e il clip atteso
cambiano solo per un play che non è schiavo e non ha i flag 0x60 (`FUN_007f3d00`). Un play per un altro attore in
una macchina senza il flag 1 passa per `FUN_007f3da0`, non letto fino in fondo: `NotImplementedError`.

**Sincronia sulle tracce** (`engine/sequence.py`). Il play della componente (0x93EBB0) prende priorità,
controllore, modo, sfumature, interrompibile, master, attesa, tenuta della posa. In coda o come prossimo, una
richiesta con attesa resta in coda anche su una traccia vuota; con un master prende i flag 2|4 e si registra nella
mappa dei master (0x1150690, `FUN_00577560`). Un elemento che parte (subito, `FUN_005770f0`, o dalla coda nel
passo, `FUN_005673c0`) segna il suo master come partito se qualcuno lo aspetta; partito dalla coda, in quel passo
non avanza. Un elemento che lascia la traccia senza il flag 2 segna il suo master come andato via (`FUN_00577140`,
dentro `FUN_00566a10`). Dopo il passo di tutte le componenti (`FUN_00571c90` → `FUN_005774a0`) la mappa avvisa chi
aspetta: per un master partito `FUN_005674b0` toglie il flag 4 agli elementi di quel master, scarta la coda fino al
primo di essi e lo avvia subito (sfumato dalla sua sfumatura d'ingresso, se positiva), con un aggiornamento di 0
(l'avviso `started`); per un master andato via 0x566930 toglie solo il flag 4. Così a 3949 il clip del Sim parte
nel passo del Sim senza avanzare, lo sportello parte dopo i passi, e tutti e due avanzano da 3950.

## JOIN e driver sincronizzato

Uno stato JOIN (`0x8022F0`, ramo +0x4D) aspetta tutti gli attori legati: chi arriva prima va in attesa 4 (e il suo
grafo gira); quando arriva l'ultimo tutti tornano liberi e in agenda, nessun grafo gira, e il driver diventa
sincronizzato (+0x3C) con quell'attore come principale (+0x40). Lo stesso fa `EnterState` su uno stato
sincronizzato; uno stato non sincronizzato lo scioglie.

Nel driver sincronizzato:

- l'aggiornamento (`FUN_008040d0`) dà il turno solo al principale; gli altri girano solo se quel turno scioglie la
  sincronia, e un JOIN che la crea ferma il giro;
- alla fine del turno del principale gli altri ne prendono lo stato corrente e l'ultimo pubblico (`FUN_008010b0`),
  e perdono il prossimo e il loop se vanno dove va lui; quando il principale arriva al suo arrivo sincronizzato ci
  arrivano anche loro;
- nei play del gruppo di sincronia (`FUN_007f3b50`) il master è il play sull'oggetto del principale, gli altri
  sono schiavi; i play per altri attori sono ammessi (`FUN_007f3da0`) e il grafo non aspetta gli schiavi né i play
  col doppio flag (`FUN_007f3d00`, come nelle macchine col flag 1);
- un attore esce verso uno stato non sincronizzato solo se ogni attore ha un arrivo e nessuno aspetta a 5 o 6.

Il driver tiene gli attori in ordine di nome (nell'abbraccio 0x50C5D66 gira prima di 0x50C5D67). Un `Play` per un
attore non legato (la macchina sociale ne ha quattro, due usati) non carica e non suona nulla.

## Verifica

`python tools/jazzwalk.py <file.ts3rec> <id oggetto> <istanza della macchina>` rifà il driver dalle chiamate degli
script, con gli altri play dell'oggetto e i suoi passi, e confronta ogni play. Le scelte a caso si cercano, prima le
sequenze più probabili (costo: meno il logaritmo della loro probabilità), fino a una che riproduce la registrazione:
così un esito che riporta al suo stesso `Random` (in `AED14D45` della macchina `sit` e negli idle) non si segue
all'infinito. Un clip si carica in un tick, in nessuno se il gioco lo tiene già, o (raro) in due (anche questo si
cerca: a 3949 i clip del frigo, mai suonati nella registrazione, escono nello stesso tick del turno). Gli oggetti
hanno un solo registro di sincronia, avvisato dopo ogni serie di passi. Un clip che le tracce lasciano cadere (un
play «subito» lo taglia) avvisa l'osservatore subito, non al passo dopo (trasporto, 4077: il reset del frigo taglia
l'idle, l'osservatore lo toglie dalla lista e i `progress` seguenti non portano più l'attore a 7). Si rigiocano anche
gli oggetti che aspettano un master degli oggetti legati: un master che qualcuno aspetta non avanza nel passo in cui
parte (lo sportello del frigo per `openDoor` del Sim, visto dal trasporto). I clip dei pattern si riconoscono dalle
stringhe impostate nel tempo (`a2o_{model}_carry_x` con `model` = `iceCreamCarton`). Col formato 8 un clip della macchina suonato in un tick
in cui il driver non si aggiorna viene da un'altra macchina che ha lo stesso clip (il trasporto del cartone dopo il
frigo, 4059) e non si confronta; più in generale un play è del driver il cui aggiornamento è cominciato per
ultimo prima di lui (nello stesso tick il driver di Pablo suona dopo quello di Samuel, 46363 in
`20261204-102424_hug`). Un clip registrato che è una variante d'età di un clip della macchina è della macchina. Di
un driver nato prima della registrazione non si confrontano i play precedenti al turno da cui parte la replica:
vengono da un grafo girato prima (`e_idle_neutral_loop_2` di Samuel, scelto a 3683 e suonato a 3684 in
`20261202-093221_hug`).
Ogni oggetto che gli script
legano al driver (`SetActor` con lo stesso handle) ha le sue tracce; se la sua traccia alla priorità della macchina
tiene ancora un clip di prima è un'altra incognita cercata. Col formato 8 confronta anche ogni turno dell'attore (tick, stati all'ingresso, attesa) e ogni
aggiornamento del driver.

Il driver del gioco è il primo il cui attore va verso lo stato chiesto dopo la prima chiamata sull'handle (per qpc:
lo stato d'ingresso 8D31B469 è comune a più macchine, e nello stesso tick un altro driver ci va prima). Gli attori
del gioco che hanno uno stato, nell'ordine in cui girano, sono i nomi a cui gli script chiedono stati, in ordine;
i turni di ognuno si confrontano. Un ponte che un altro driver punta su questo handle scatta al primo turno
registrato in cui l'attore di quel driver parte dallo stato chiesto. Quale driver del gioco abbia quell'handle non
è registrato: nell'ordine in cui gli script entrano o chiedono il primo stato di ogni handle, il primo driver non
ancora preso il cui attore va verso quello stato dopo la chiamata (due ponti chiesti nello stesso tick dal sociale
9AB805D0837A5F20 di `20261204-102424_hug`: i driver non girano nell'ordine delle richieste).

Dentro un tick, di solito il gioco aggiorna i driver, poi fa il passo d'animazione, e dopo arrivano le chiamate degli
script: il replay aggiorna il driver e poi passa agli eventi del tick. Non sempre però. Gli eventi che il gioco ha
registrato prima del primo aggiornamento del driver in quel tick (per qpc) vengono prima dell'aggiornamento:

- un ponte: a 46720 libera l'attore prima dell'aggiornamento, poi x entra nel JOIN e aspetta a 4, e y aspetta il suo
  ponte a 5;
- le chiamate di un driver acquisito e messo in moto nel tick in cui si aggiorna per la prima volta: 20FB8E7D a 3992
  in `20261202-093221_hug` (`AcquireDriverNoYield`, poi tre aggiornamenti dopo le chiamate).

Un driver acquisito prima della registrazione (i driver del viso e degli idle di un Sim nascono con il Sim) vuole il
suo handle come quarto argomento, il primo argomento delle chiamate degli script su di lui; il driver del gioco è
quello il cui attore per primo va verso lo stato che l'handle chiede. Il suo attore parte da dove lo trova il primo
turno registrato dal primo play dell'oggetto in poi (formato 8: stato, loop, prossimo, attesa), con tutti i clip
della macchina già caricati, e turni e aggiornamenti si confrontano da lì; i suoi parametri sono ignoti e si
cercano come il caso: la prima volta che un `SoPn` legge un parametro mai impostato, il valore è una scelta tra i
casi del nodo e un valore che nessun caso nomina. Fanno eccezione età e specie del suo attore: sono quelle che gli
script danno a un altro driver dello stesso oggetto (`sim_ages`). Cercata, l'età dell'idle di Samuel in
`20261204-102424_hug` usciva bambino, e il modello suonava la variante da bambino di `a_idleBlend_16frames_x`.
Finché non ha un clip nostro, l'attore gira quando il gioco l'ha
fatto girare, e la sua attesa cambia come l'hanno cambiata gli avvisi dei clip di prima: i `set_state` dentro un
`started`, `progress` o `ended` registrato (una chiamata si scrive al ritorno, quindi la voce che contiene un
`set_state` è la prima scritta dopo di lui e cominciata prima di lui). Il viso del terzo Sim in
`20261204-102424_hug` è liberato così a 46291 da un clip messo in coda prima della registrazione. I clip di prima
che l'osservatore ha sentito (al loro inizio, o negli ultimi 35 fotogrammi) e che non sono finiti vanno sulla
traccia dal tick del primo avviso, con durata e tempo registrati e il blend d'uscita più comune della macchina. Se
non ce n'è, la traccia può ancora suonare un clip ignoto con 60 fotogrammi da finire al primo turno (uno stato loop
rigioca quando la traccia ne ha al più 60, `FUN_00800150`; il viso del terzo Sim dell'abbraccio mette in coda a 3732
e aspetta ancora quando a 3747 un play «subito» taglia). Si cerca se quel clip c'è e se si può tagliare: l'idle di
Samuel in `20261204-102424_hug` lo taglia a 46257 con `e_idle_neutral_loop_2`. Si cerca anche il byte +0x73
dell'attore, «entrato in uno stato loop da fuori e senza aver suonato da allora», che le registrazioni fino all'8
dicembre non hanno: con lui un Play con AT_END taglia invece di aspettare (lo stesso idle: 7C345E4E non suona
niente, e il play a 46257 è «subito»). Pesa 3 a 1 per il no, e la ricerca arriva a 100000 corse: il viso 20A308D6
dell'abbraccio vecchio ne vuole 19348. In ogni tick il driver si aggiorna quante volte l'ha fatto il
gioco: gli aggiornamenti in più girano gli attori che il modello ha in agenda, non quelli che gira solo perché li
ha girati il gioco (due a 3684 per gli idle di Samuel nell'abbraccio, un turno; due a 46295 per un idle di
`20261204-102424_hug`, due turni: lì il cancello del loop alza il byte +0x146 del driver, `FUN_00800150`, e il
gestore lo riaggiorna). La replica finisce in uno stato d'uscita solo dopo l'ultima richiesta degli script (un idle
entra in A0482D0D e poi gli si chiede il loop).

Un esito a caso può decidere solo lo stato prossimo, e il clip di prima solo le attese, senza un play che lo
dica: trovata una sequenza che riproduce i play, se i turni differiscono si cambia una scelta alla volta,
dall'ultima (il resto come prima, o il più probabile), finché i turni non coincidono del tutto, o almeno in tick e
stati; fino a tre giri.

Scena `sit`, macchina 5C500C0DE441695C, Sim D43300F42DCF7BD0:

- `20261201-182612_sit.ts3rec` (formato 7): **12 play su 12** uguali (tick, clip, modo, richiesta, specchio);
- `20261201-185946_sit.ts3rec` (formato 8): **12 play su 12**, **44 turni su 44**, **55 aggiornamenti su 55**;
- `20261202-090143_sit.ts3rec` (formato 8, stringhe giuste; qui `AcquireDriver` finisce dopo e l'handle si legge dal
  primo `SetActor` del Sim): **12 play su 12**, **44 turni su 44**, **57 aggiornamenti su 57**. È questa
  registrazione che mostra l'ordine in ampiezza del grafo: a 5184 il `Play` di `AED14D45` va in attesa prima del
  `Random` figlio del `Select`, che gira alla ripresa e rimette l'attore in agenda nello stesso tick.

Dopo che l'attore è arrivato nello stato d'uscita (grafo vuoto, niente da fare) il driver non suona più: i play
successivi dello stesso clip (`a_idle_neutral_loop_1` a 11890) vengono dalla macchina degli idle e non si
confrontano.

**Nascita di un Sim.** Quando il gioco crea un Sim, prima di ogni driver suona sulla sua traccia 10000
`a_idle_neutral_loop_1` col controllore a velocità (velocità 1), subito, con le sfumature −1 della traccia,
interrompibile e con la tenuta della posa. Non è una chiamata Jazz. Così tutti i 13 Sim nati nelle registrazioni dal
4 dicembre in poi; prima il registratore non teneva il clip interno di quel controllore, e `ts3rec.mark_births`
prende per nascita il primo play di un oggetto fatto con quel controllore, a 10000 e subito, senza clip
(`tools/sequence.birth_idle`). Nello stesso tick gli script acquisiscono:

- l'idle E9A2077ED45629FF (`Idle`): `x:Age`, `x:InBadMood` = No, `x:Sex`, `x:Species` = Human, `x:ScriptPosture` =
  Standing, `SetActor x`, `EnterState x Standing`, poi `IsFairy` = No e `HighLOD` = No;
- il viso F145720134D0738E (`facial_idle`): `Mirrored` = No, gli stessi cinque parametri, `SetActor x`, `EnterState
  x Enter`.

Due tick dopo chiedono all'idle `standing_idle` (flag 0x1C0); poi rimettono `x:InBadMood` ogni 40–50 tick circa. Il
viso resta in Enter finché gli script non chiedono la faccia dell'umore (`FacialNone`, `FacialHappy`, flag 0x46).
L'idle gira subito fino a D1FE865E e lì aspetta il cancello del loop (`FUN_00800150`): finché il primo idle ha più
di 60 fotogrammi da suonare, 16 tick. I nomi vengono da `tools/jazznames.py`.

`tools/scene.py` dà tutto questo a un Sim con `"life"` (età e sesso dall'outfit; giovane adulto come Adult, non
visto). Con le scelte dell'idle trovate da `tools/jazzwalk.py` (`"idle_choices"`) e i passi d'animazione registrati
(`tools/scenecheck.py --plays --steps`), tutti i 13 Sim nati in `20261204-102424_hug`, `20261211-180409_child`,
`-181301_dog` e `-184301_cat` hanno le richieste alle tracce uguali al gioco (tick, priorità, modo, clip). I passi
contano: a 11507 di `20261211-180409_child` il gioco fa un passo di 0,333 s dopo un singhiozzo, e senza di lui gli
idle seguenti escono 9 tick dopo.

Viso del Sim, macchina F145720134D0738E (priorità 17500), il suo attore parte da 490F64F3 con attesa −1:

- `20261201-185946_sit.ts3rec`, handle 206256A7: **6 play su 6** (compreso lo `Stop` a 11759), **24 turni su 24**,
  **49 aggiornamenti su 49**;
- `20261202-090143_sit.ts3rec`, handle 20EBC427: **8 play su 8** (`Stop` a 5362), **24 turni su 24**,
  **46 aggiornamenti su 46**.

Idle del Sim, macchina E9A2077ED45629FF: l'attore parte da A0482D0D; lo script chiede 7C345E4E (flag 0x1C0) e a
ogni giro sceglie lui l'idle con `SetParamString AnimationName`, che lo stato C9FB4BDD suona dal pattern.

- `20261202-090143_sit.ts3rec`, handle 20C3961C: **1 play su 1** (`a_trait_athletic_x` a 5496, un tick dopo il
  turno per il caricamento), **4 turni su 4**, **31 aggiornamenti su 31**; i parametri ignoti trovati portano da
  D1FE865E a C9FB4BDD. La registrazione finisce prima del secondo idle.
- Nelle registrazioni del 1° dicembre le stringhe sono vuote (`docs/registratore.md`): il pattern non dà un nome e
  la verifica si ferma (`NotImplementedError`).

Frigo, macchina 7E92FB0B2A7DB996, `20261202-092529_fridge.ts3rec`, Sim D43300F42DCF7BD0 con lo sportello
(D43300F3E452CC10) e il cartone (D43300F5EA89ED50): **5 play su 5** (3949 sportello aperto, Sim master e sportello
schiavo; 3985 cartone tirato fuori, Sim master, cartone e sportello schiavi), **11 turni su 11**, **14
aggiornamenti su 14**. Le tracce, rigiocate dalle richieste registrate (`tools/sequence.py`), coincidono con
l'albero del gioco: lo sportello in 124 fotogrammi su 124 (`tree=4007D3F0`), il Sim da 3948 a 4077; dopo, il
controllore che riscala il tempo (sotto) e prima la camminata, non replicati.

Altri driver delle stesse registrazioni, trovati dagli stati che gli script chiedono:

- `20261202-090143_sit.ts3rec`, macchina AD22DDDC9E3C4DF0, oggetto D43300F3E452CCF0, handle 20E1489E: **3 play su
  3**, **12 turni su 12**, **19 aggiornamenti su 19**;
- `20261202-092529_fridge.ts3rec`, idle E9A2077ED45629FF di Pablo, handle 20D7C1DD: **2/2**, **11/11**, **19/19**;
- `20261202-093221_hug.ts3rec`, idle di Samuel (D43300F4DB5BEE60), handle 20B4BEA0, nato prima della
  registrazione: **1/1**, **9/9**, **10/10** (ha messo in luce gli eventi necessari);
- stessa registrazione, viso F145720134D0738E del terzo Sim (D43300F42DCF7C00), handle 20A308D6: **13/13**,
  **40/40**, **45/45** (il clip di prima sulla traccia e la scelta dello stato prossimo a 4168). Un clip del viso
  dura 0 (`a_expression_happy_x`, un fotogramma): su un percorso sbagliato uno stato loop lo rigioca all'infinito,
  e quei percorsi si scartano.

Un driver del pool, acquisito prima della registrazione ma legato dopo (primo turno registrato senza stato), parte
slegato come uno nuovo.

Le macchine degli altri handle si trovano così: la chiamata `AcquireDriver`/`AcquireDriverNoYield` le nomina, se è
nella registrazione. Altrimenti `tools/whichmachine.py` cerca le macchine che hanno:

- gli stati chiesti dagli script e quelli dei turni del driver del gioco (`game_drivers`);
- i clip che il driver suona nei suoi aggiornamenti, o una loro variante d'età.

Nel `20261202-093221_hug` restano così una sola macchina per ogni driver che suona. Sono 5ED9E290F977D5A1 anche
20B813C9 (Pablo) e 20B08FAF (Samuel, anziano). Con l'attribuzione dei play e le varianti d'età coincidono: Pablo
**5/5**, **30/30**, **41/41**; Samuel **6/6**, **33/33**, **47/47**. Chi non suona resta tra molte macchine:

- 205D838C e 20BEF4BB, stato 27F8B66A: 31 macchine;
- 20298B6A: 1029 macchine.

20AB1072 con AABA59F2493823FE dà 0 play, 2 turni e 23 aggiornamenti uguali.

Macchina E637D3101B3522DE: suona su un oggetto il clip che `{AnimationName}` nomina (`o_s_walk_base_loop`). È
acquisita con `AcquireDriverNoYield` e, nello stesso tick, aggiornata tre volte dopo le chiamate. Quattro oggetti:

| Registrazione | Oggetto | Play | Turni | Aggiornamenti |
|---|---|---|---|---|
| `20261202-093221_hug` | D43300F5EA941660 | 1/1 | 2/2 | 3/3 |
| `20261202-092529_fridge` | D43300F5EA89E430 | 1/1 | 2/2 | 3/3 |
| `20261202-090143_sit` | D43300F5EA6723E0 | 1/1 | 3/3 | 19/19 |
| `20261204-102424_hug` | D43300F5FB4A6980 | 1/1 | 2/2 | 3/3 |

Nel `sit` l'oggetto rilascia il driver a 5267 e nello stesso tick ne acquisisce un altro: il pool gli ridà lo stesso
driver del gioco. Per questo i play dopo il qpc di `ReleaseDriver` non sono del replay.

Trasporto del cartone, macchina BA400594848FC039 (flag 0x9), stessa registrazione del frigo, handle 203377C3
acquisito a 4056: **8 play su 8** (4059 idle, `carry_x` a 30000 e `carry_iceCreamCarton`; 4121 `putDown` di Sim e
cartone, poi lo `Stop` a 30000; 4134 `a_idle_JazzUtility` a 6000 e lo `Stop` a 10000), **12 turni su 12**, **22
aggiornamenti su 22**. Ha messo in luce lo `Stop` a fine grafo, il flag 8 della macchina, la traccia vuota non
interrompibile, il precarico che non ferma i turni, e (in jazzwalk) gli schiavi di altri oggetti e l'`ended` subito.

Abbraccio, macchina sociale 559FB38B089A635E, `20261202-093221_hug.ts3rec`:

- Pablo D43300F42DCF7BD0 (x, flag 0x40) abbraccia Samuel D43300F4DB5BEE60 (y, flag 0x62, col ponte dall'idle di
  Pablo): x arriva nel JOIN DC402D65 a 3690 e aspetta a 4, y aspetta a 5; il ponte scatta a 3706, a 3707 y raggiunge
  il JOIN, il driver diventa sincronizzato con y principale, e a 3708 escono `..._y` (master, su Samuel) e `..._x`
  (schiavo, subito): **2 play su 2**, **4 turni su 4** di x, **7 su 7** di y, **14 aggiornamenti su 14**;
- il pettegolezzo che Samuel avvia a 4182 (stessa macchina, due ponti, entrambi gli attori a 0x62): **2 play su 2**,
  **4 + 3 turni**, **6 aggiornamenti su 6**;
- le tracce (`tools/sequence.py`, 3706–3800): Pablo 95 fotogrammi su 95, Samuel 94 su 95 (3706, un idle a peso 0
  scelto prima). L'albero di un oggetto è quello del proprietario con più fotogrammi i cui clip lo nominano negli IK:
  il clip di Pablo nomina anche Samuel.

Abbraccio rifatto, `20261204-102424_hug.ts3rec` (registratore con il controllore a velocità; Samuel è anziano):

- driver di passaggio 5ED9E290F977D5A1 di Pablo (handle 2025A99E): **5/5**, **34/34**, **45/45**; di Samuel
  (20F807C8, con le varianti d'età): **5/5**, **34/34**, **47/47**;
- sociale 559FB38B089A635E (Pablo, e Samuel con l'handle 20069E3E): **2/2**, **6 + 3 turni**, **13/13**;
- sociale 9AB805D0837A5F20 (complimento, Samuel e Pablo con due ponti nello stesso tick): **4/4**, **4 + 8 turni**,
  **12/12**;
- idle E9A2077ED45629FF di tre Sim di passaggio dietro il controllore a velocità: D43300F5FB4A6D20 (209B84E9)
  **6/6**, **51/51**, **59/59**; D43300F5FB4A6E60 (205BDC5E) **4/4**, **42/42**, **46/46**; D43300F5FB4A6ED0
  (20B5B195) **2/2**, **21/21**, **23/23**;
- viso F145720134D0738E di D43300F5FB4A6D20: nessun play, **2/2** turni, **19/19** aggiornamenti.

Bambino, `20261209-193924_child.ts3rec` (scena `child`: Pablo D43300F42DCF7BD0 abbraccia un bambino appena creato,
D43300F627B3A2B0; il registratore salva la dword +0x70 degli attori):

- sociale 559FB38B089A635E (Pablo, e il bambino con l'handle 20EF5BCA): **2/2** (`a2c_soc_Neutral_FriendlyHug_..._x`
  e `_y`: la prova a due età), **6 + 3 turni**, **13/13**;
- passaggio 5ED9E290F977D5A1 di Pablo e del bambino: **5/5**, **25/25**, **35/35** ciascuno;
- 73241138FC4427F1 di Pablo e del bambino: nessun play, **2/2**, **13/13**;
- E637D3101B3522DE di D43300F627B3A240 e D43300F627B39E90: **1/1**, **2/2**, **3/3**;
- nati prima della registrazione: viso del bambino (209384BD) **1/1**, **5/5**, **18/18**; viso di Jennifer
  D43300F42DCF7C00 (20DA08F7) **14/14**, **40/40**, **49/49**; idle del bambino (20E62B62, varianti `c_`) **3/3**,
  **18/18**, **19/19**. Qui i byte +0x72 e +0x73 del primo turno si leggono, non si cercano.

Il driver del gioco di un handle nato prima della registrazione: due idle chiedono lo stesso stato (quello di
Jennifer prima di quello del bambino), quindi tra i driver il cui attore ci va si prende quello i cui aggiornamenti
hanno suonato sull'oggetto un clip della macchina, se c'è.

## Ancora fuori

- **Aggiornamenti da fuori**: il gioco aggiorna tutti i driver di un Sim insieme, senza motivo nella macchina, ogni
  27–32 tick (0,9–1,07 s; 11494, 11523, … nella registrazione del formato 8). Nelle scene viste danno solo turni
  bloccati; la verifica li forza e li conta. Chi li chiede non è letto.
- **Controllore che riscala il tempo** (vtable 0xFC3140, costruito a 0x56FAD0): avvolge un altro controllore (+0x2C)
  e lo fa andare a velocità data (+0x30: l'aggiornamento passa velocità × dt; i tempi sono quelli interni per la
  velocità, 0x56F960 e 0x56F980). Il modello lo suona con `sequence.Scaled`; dal 4 dicembre il registratore salva
  il clip interno nei campi del clip e la velocità a `raw + 0x7C` (`Anim.speed`). In `20261204-102424_hug` tre Sim
  di passaggio suonano `a_idle_neutral_loop_1` così (velocità 1), e i loro idle coincidono (sotto). Nelle
  registrazioni precedenti il clip interno manca e per il modello dura 0, salvo il primo play di un Sim, che è il suo
  idle di nascita (sopra, «Nascita di un Sim»): così gli idle di D43300F5EA941770 (`20261202-093221_hug`, handle
  2059BDD2) e di D43300F5EA672C50 (`20261202-090143_sit`, handle 20CB9D6B), prima diversi di 13 e 9 tick, ora
  coincidono: **6/6, 52/52, 58/58** e **8/8, 66/66, 74/74**. Il nodo della posa del controllore
  non è letto.
- **Caricamento**: quanto dura è stato della simulazione (I/O e cache): un tick, nessuno per un clip già
  tenuto, raramente due (il precarico del trasporto a 4132).
- **Sincronia, casi non visti**: l'ordine in cui la mappa dei master avvisa più master nello stesso passo
  (qui in ordine d'inserimento, nel gioco per bucket).
- **Driver sincronizzato, parti non lette**: una `RequestState` mentre è sincronizzato (`FUN_008028e0` la mette in
  una coda a +0x44 per il principale: `NotImplementedError`), cosa fa 0x7691E0 con `FUN_007fd450` e col segno
  d'interruzione che sposta sull'oggetto liberato, gli eventi che l'aggiornamento manda per gli attori fuori agenda.
- Non visti, e quindi `NotImplementedError` o non modellati: nodi `Prop`, `SoDn`, operazioni sull'attore diverse
  dallo specchio, richieste con i flag 0x200 o la priorità, la pausa (attesa 6), i flag `Rand` 1, un play per un altro attore che ha uno stato in una macchina
  senza flag 1 e non sincronizzata (`FUN_007f3da0`: non suona).

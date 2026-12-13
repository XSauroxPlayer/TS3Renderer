# Albero di pose (TS3W.exe 1.67)

Come il gioco arriva dalla clip alla posa disegnata. Letto in Ghidra (`all.c` di
`TheSims3AspirationSystem/out/tmp/native_ik`), disassemblando l'exe dove Ghidra non ha creato la funzione, e
controllato sulla registrazione `20261201-152529_clips.ts3rec` (formato 3, Pablo, velocità 1).

## Dal thread di simulazione al disegno

- A ogni fotogramma di simulazione (1/30 s) il thread di simulazione serializza l'albero di pose di ogni oggetto
  nel messaggio FrameDB.
- `ObjectUpdate` (`FUN_00940b10`) riceve due flussi: `cur` (fotogramma nuovo) e `prev`. Per ciascuno ricostruisce
  l'albero (`FUN_0054c8c0` → `FUN_0054c330` → fabbrica `FUN_0054ca90(tipo)`, poi `nodo->vt[10](flusso)`).
- I due alberi stanno sotto un miscelatore fisso (tipo D4E4CCF8) con pesi `1 - interp` e `interp`. La valutazione è
  `nodo->vt[2](ctx, posa)`; poi `FUN_00573430` costruisce le matrici.
- La posa di un fotogramma di simulazione viene messa in cache: quando c'è, al posto dell'albero viene valutato un
  nodo B3F291F8 che la copia. Quale fotogramma (misurato, `tools/compare.py`):
  - un aggiornamento con fotogramma F valuta prima da soli gli alberi dei fotogrammi arrivati dall'ultimo
    aggiornamento: F, oppure F − 1 e F;
  - poi valuta la miscela di F − 1 (figlio 0) e F (figlio 1); dove c'è la cache, ogni figlio è l'uscita
    dell'ultimo albero di quel fotogramma;
  - un fotogramma rimandato sostituisce il vecchio.

  Il motore usa così le proprie pose: sulla registrazione `child`, 1516 cache su 1520 (le altre 4 sono di prima
  della registrazione).

- **Gli alberi valutati sono quelli della simulazione** (`python tools/treematch.py <rec>`: su tutte le
  registrazioni, ogni albero non in cache uguale nodo per nodo, campi serializzati compresi, alla memoria dei nodi
  registrati). Il record `TREE` del fotogramma S porta l'albero di S − 1 (`cur`) e quello di S (`prev`). La chiave
  di un clip nel record è tipo, gruppo, istanza; nel nodo istanza, tipo, gruppo. Le due quote della miscela sono
  `1 − interp` e `interp` del record. Il miscelatore valuta gli strati solo fino al primo senza maschera (una clip
  senza maschera di tracce, o un nodo che non ne ha nessuna sotto; il Reset ne ha una): gli strati sotto (spesso le
  pose tenute a priorità 6000) restano nel record ma non vengono valutati.

- Il calendario (`FUN_00940b10`, riprodotto in `engine/poser.py`). Ogni record comincia con `u32 flags`: bit 0
  c'è un albero; bit 2 del record nuovo (o interp < 0, o nessun albero vecchio) l'albero nuovo da solo, senza
  miscela; bit 1 (del record nuovo da solo, di uno dei due per la miscela) gli alberi passano dalla cache, altrimenti
  la miscela contiene i due alberi interi e li valuta a ogni aggiornamento (misurato: la regola spiega ogni
  aggiornamento di ogni registrazione).
- Chi accende i bit (la simulazione; misurato su tutte le registrazioni, lo scrittore non è ancora letto):
  - bit 3 sempre acceso;
  - bit 1 (cache) mai quando l'albero nomina un altro oggetto (bersaglio dello sguardo, record IK delle clip su un
    altro oggetto) né in un oggetto senza sguardo; acceso negli altri fotogrammi, tranne un tratto di 425 fotogrammi
    di un gatto (`181410_cat`, formato 8) senza riferimenti esterni;
  - bit 2 (da solo) in 70 record: uno stacco, una clip nuova a tempo 0 al posto di un'altra senza transizione;
    anche senza stacco quando gli script spostano un oggetto di colpo (`20261202-092529_fridge`, 4022: Pablo, con la
    sua clip che continua, all'evento `fridge_get` a 0,6667 s, quando la vaschetta gli passa in mano). Una scena lo
    riceve come chiamata `cut` (`tools/rec2scene.py --looks` la legge dalla registrazione);
  - interp < 0 in circa un aggiornamento su dieci (dipende dai tempi del disegno).
- La cache di un oggetto (`FUN_00573ea0`, `FUN_00573f20`) ha due posti (fotogramma, posa). Cercare il fotogramma f
  svuota ogni posto con fotogramma u tale che f − u > 2; un fotogramma nuovo prende il posto del più vecchio. Un
  oggetto «sporco» (`FUN_00573820`, il bit 0 di render state +0x34 o il byte +0x10 dell'oggetto a +0x24) la svuota
  all'inizio dell'aggiornamento (`FUN_00573f80`): 1 o 2 volte per registrazione.
- **`python tools/posercheck.py <rec>`**: `engine/poser.py` esegue ogni aggiornamento dai soli record TREE, senza i
  nodi registrati, e la posa disegnata, le matrici e gli stati lasciati sono identici al bit su tutte le
  registrazioni di formato 9 (circa 2300 aggiornamenti ciascuna). Dalla registrazione prende solo gli ingressi del
  gioco: il contesto (mondo, dt, flag), l'orologio e la fase casuale del respiro, la scena (slot degli altri
  oggetti, bersagli dello sguardo), la forma del corpo quando manca l'outfit, gli stati e le pose in cache di prima
  della registrazione, e quando il gioco ha svuotato la cache.

Conseguenza: **il tempo di clip non scorre in modo continuo**. Ogni albero porta il tempo di clip del suo
fotogramma di simulazione (sempre un multiplo di 1/30 s, a meno dell'arrotondamento float32); la posa disegnata è
la miscela di due pose intere secondo `interp`.

## Flusso

Oggetto flusso: `int[0]` = cursore negativo (0 a fine dati), `int[3]` = base di lettura; il prossimo byte è a
`base + 1 + cursore`. Record di un oggetto: `u32 size`, `u32 flags` (bit 0 = c'è un albero), poi l'albero.

Nodo: `u32 tipo` (letto da chi lo crea), `f32 peso`, corpo del tipo (`vt[8]`), `u32 nFigli`, poi i figli.

Lettore: `engine/tree.py` (`read`), provato su tutti i record delle registrazioni (finisce sempre esattamente a
`size + 4`); `python tools/timeline.py <rec> [fotogramma] [quanti]` stampa l'albero di ogni fotogramma di
simulazione con nomi delle clip, tempi e pesi. Nel `TREE` del registratore `cur` è il record del fotogramma
`simFrame` e `prev` quello di `simFrame + 1` (i nomi sono al contrario).

Corpi letti dal disassemblato (slot 8 della vtable), campi indicati con il loro posto nel nodo:
- IK (F3F23A79, 7419E37C radice, 5419E34E interno; `FUN_0054f6a0`): `u8` +0x28, `u8` +0x29, `f32` +0x24 (peso voluto);
- sguardo 87EB0331 (`FUN_00555660`): `3 f32` +0x30 (scostamento), `u64` +0x40 (oggetto), `i32` +0x48 (slot);
- direzione 073BB514 (`FUN_0055df30`): `f32` +0x38, `f32` +0x3C, `u8` +0x54, `u32` +0x4C, `u32` +0x50 (modo), `u32` +0x58;
- 06B264EA (`FUN_0055dc20`): `4 f32` +0x40, `3 f32` +0x30;
- miscelatore 93DFFDC3 (`0x5552F0`): `u32 n` e per ogni strato `u32 priorità` (quella di Jazz: 10000 normale,
  17500 espressioni del viso) e un nodo completo; poi `nFigli` = 0;
- F40282A6, D3DFC020, 33E02B1D: niente.

Corpo del nodo clip (53DEEC77): `u8 flags` (bit 0 = chiave 1, bit 1 = chiave della maschera, bit 2 = allo
specchio), le chiavi
presenti (`u32 tipo, u32 gruppo, u64 istanza`), `f32 tempo` in secondi, `f32 passo` (1/30), `u8 nCatene - 1`, e per
ogni catena IK `u8 n - 1` e `n` record `{u64 idOggetto, u32, u32}`.

## Nodi

Classe base: vtable 0xFC20E0, costruttore `FUN_0054c540`, peso a +0x1C. Slot della vtable: 0 tipo, 2 valuta
`__thiscall(nodo, ctx, posa)` (tutte `ret 8`), 3 aggiungi figlio, 7/8 corpo in scrittura/lettura, 9/10
scrittura/lettura comuni (0x54C5F0 / 0x54C3E0).

| vtable | tipo | valuta | note |
|---|---|---|---|
| FC210C | 13EA6F90 | 54CD70 | |
| FC2174 | F40282A6 | 54D090 | sempre sopra il miscelatore |
| FC21A0 | 33E02B1D | 54D210 | reimposta la posa (`FUN_005744a0`: la posa di riposo del rig, misurato) e mette la maschera a 0 su ogni osso |
| FC21CC | D3DFC020 | 54D380 | miscela due figli (sfumatura tra clip) |
| FC21F8 | D4E4CCF8 | 54DAF0 | miscela i due fotogrammi di simulazione |
| FC224C | 53DEEC77 | 54E950 | **clip**: chiave a +0x398, chiave della maschera di tracce (0x033260E3) a +0x3A8, tempo a +0x3C0, passo a +0x3C4, `u8` a +0x3C8 = clip **allo specchio** (`pose.mirror`, `FUN_00584470`: finito il campionamento, osso per osso nell'ordine del rig e secondo i suoi flag, 4/8/0x10 scambiano posizione/rotazione/scala con l'osso dell'altro lato, 1 riflette la posizione per `(-1, 1, 1, -1)`, 2 la rotazione in `(-x, y, z, -w)`; scena sit, 295 valutazioni a 0) |
| FC22B0 | 9419C8AB | 54F360 | |
| FC2330 | F3F23A79 | 550920 | IK |
| FC238C | 93DFFDC3 | 554CA0 | miscelatore |
| FC23EC | 87EB0331 | 559360 | **sguardo** (`engine/lookat.py`; umani e animali, sotto) |
| FC247C | 060D998E | 55BE00 | |
| FC24A8 | 065F6BC2 | 55CC70 | |
| FC2554 | B3F291F8 | 55D2E0 | posa in cache di un fotogramma |
| FC25D8 | 06662B00 | 55D4B0 | |
| FC2604 | 06B264EA | 55DCB0 | sopra una clip che sta uscendo (peso che scende) |
| FC2678 | 073BB514 | 55E8A0 | **direzione** (`engine/heading.py`; scena sit, 907 valutazioni a 0): passa la posa del figlio; se il contesto lo chiede (byte +0x54, bit 2) porta l'angolo che tiene (+0x38) in -π..π, lo tiene entro ±π/2, lo avvicina dall'angolo precedente (contesto +0x9C) di al più `dt / 0,1 * π` e lo lascia nel contesto (+0x11C, byte +0x160 a 1). Nei modi (+0x50) 0x100, 0x10000, 0x900, 0xA00, 0xB00 gira attorno al secondo asse `b__Neck__` di 0,66 volte l'angolo e `b__Spine0__` di 0,33 (`q_giro ⊗ q_osso`, seno e coseno x87 del mezzo angolo, nessuna normalizzazione). Modo 0x800: niente. Modi degli animali (0x200..0x700, 0x4400; `FUN_0055dd40`): un secondo angolo, laterale (+0x3C), tenuto entro ±π/4 nei modi 0x200 e 0x600 e ±π/2 negli altri, avvicinato allo stesso modo dal contesto +0xA0 e lasciato a +0x120; `b__Neck0__` gira di `(angolo − laterale/2)·0,33`, `b__Spine0__`..`b__Spine5__` (fino a Spine4 nel modo 0x4400) ciascuno di `laterale/6` (o /5), e il delta della radice in fondo alla posa (+0x19B10, che legge FC29A8 sopra) diventa il giro di `−laterale/2` con vettore nullo. Verificato sul modo 0x300 (gatto, 353 nodi a 0). Il byte +0x54 del nodo acceso (giro fisso π/6 del collo, segno opposto) e i modi 0xD00, 0xE00, 0x4500, 0x4600 non visti, non riprodotti |
| FC2848 | 0B1DC7DC | 562970 | solo negli animali, fra lo sguardo e FC29A8: passa la posa del figlio (2886 nodi su 2886, cane e gatto) |
| FC2950 | 0BB6D0A5 | 5655E0 | solo negli animali, fra l'additivo e il mixer: cambia solo la scala y e z di `b__Chest__` (circa 1,0056: il respiro?); da leggere |
| FC29A8 | 0BFF764E | 565980 | solo negli animali, fra FC2848 e l'IK radice: se il contesto lo chiede e il delta della radice in fondo alla posa non è l'identità, lo applica a `b__ROOT_bind__` (`engine/pets.py root_bind`). Il delta lo scrive solo il heading degli animali sotto di lui; senza heading è l'identità (1184 alberi di cane e gatto). 1044 + 685 nodi a 0 |

In registrazione compaiono anche le vtable FC3488 e FC3448: due sottoclassi del nodo IK (stessa valutazione
0x550920, stesso corpo nel flusso), la prima radice dell'albero di un fotogramma, la seconda sotto 87EB0331.

Forma tipica dell'albero di un Sim che esegue una clip:

```
D4E4CCF8                      miscela dei due fotogrammi
  FC3488  peso 1 - interp
    87EB0331
      FC3448
        F40282A6
          Miscelatore
            Clip              (o D3DFC020 con due clip durante una sfumatura)
  FC3488  peso interp
    ...
```

## Cosa fa ogni nodo (misurato su 1.159 alberi)

Dal basso verso l'alto, confrontando l'uscita di ogni nodo con quella del figlio:

| nodo | cosa cambia | stato |
|---|---|---|
| Clip | le ossa con una curva; nella registrazione di riferimento le altre hanno la posa di riposo del rig | riprodotto, identico al bit (vedi sotto) |
| 06B264EA | niente (uscita identica al figlio) | riprodotto |
| D3DFC020 | miscela i due figli con il peso del secondo, solo sulle ossa che la maschera lascia passare | riprodotto, identico al bit (vedi sotto) |
| Miscelatore 93DFFDC3 | somma i figli a strati per peso residuo, poi divide e normalizza; le ossa senza peso (gli slot) prendono la posa di riposo del rig | riprodotto, identico al bit (`engine/mixer.py`, `python tools/mixer.py <rec>`: 0 su 2.092 valutazioni) |
| F40282A6 | somma il buffer additivo del contesto (+0x4C): posizione, quaternione, scala | riprodotto, identico al bit |
| IK FC3448 | solo `b__ROOT_bind__` (catena di un osso) | riprodotto, identico al bit |
| 87EB0331 | quaternioni di collo, testa e occhi (sguardo) | riprodotto, identico al bit |
| IK FC3488 | quaternioni di coscia, polpaccio, piede, braccio, avambraccio, mano | riprodotto, identico al bit |
| D4E4CCF8 | miscela i due fotogrammi | riprodotto, identico al bit |
| matrici | `M[i] = L[i] @ M[genitore]`, scala sulle righe della rotazione | riprodotto, identico al bit |

**Ordine delle operazioni in float32** (letto dal disassemblato, è ciò che dà l'uguaglianza al bit):

- miscelatore (`FUN_00554ca0`, `engine/mixer.py`): peso residuo 1 per osso; per ogni figlio, in ordine di lista,
  e per ogni osso con il bit 0x20 del rig: `w = peso del figlio (+0x1C) * residuo`, per la maschera del figlio se
  c'è; se `w > 0`: `residuo -= w`, posizione e scala `figlio * w + somma`, quaternione `w * figlio + somma`
  oppure `somma - w * figlio` se il prodotto scalare `(xx' + zz') + (yy' + ww')` è negativo. Il primo figlio
  senza maschera è l'ultimo letto. Alla fine (`FUN_0057d150`): se il peso sommato supera 0,005, tutto per
  `1 / peso` e quaternione normalizzato con due passi di Newton; altrimenti posa di riposo;
- additivo (`FUN_0054d090`): `n = (x² + z²) + (y² + w²)`, `r = rsqrt(n)`, `q * ((1 - r*r*n) * (0.5*r) + r)`, un
  solo passo di Newton, saltato se `n` non è positivo;
- miscela dei fotogrammi (`FUN_0054daf0`, `engine/blend.py: frame_blend`): tutte le ossa, senza maschera, peso
  del secondo figlio (+0x20); `A + (B - A) * w` su posizione e scala; quaternione uguale, oppure `A - (B + A) * w`
  se il prodotto scalare `(xx' + zz') + (yy' + ww')` non è positivo; due passi di Newton nella forma
  `(1 - r*r*n) * (0.5*r) + r`. Coppie delle somme e forma del passo diverse da quelle di D3DFC020;
- matrici (`FUN_00574560`, `engine/pose.py: matrices`): `FUN_005775a0` moltiplica il quaternione per √2
  (0x3FB504F3), così i prodotti sono già doppi: diagonale `(0.5 - a²) + (0.5 - b²)`, il resto `wz + xy`,
  `xy - wz`...; ogni riga per la sua scala; `FUN_00574330` moltiplica per la matrice del genitore sommando i
  quattro termini della riga da sinistra a destra.

Un aggiornamento può valutare lo stesso oggetto più volte (più alberi nei record di un aggiornamento): le matrici
registrate sono quelle dell'ultima valutazione.

**Buffer additivo** (`FUN_0054d090`): per ogni osso 0x30 byte come la posa. `pos += d.pos`;
`quat = normalizza(quat + d.quat)` (somma componente per componente, rsqrt con un passo di Newton, saltata se la
norma è zero); `scala += d.scala`. È la forma del corpo e del viso del Sim: sposta 124 ossa (tutti gli slot e i
bersagli, le ossa del viso), cambia la scala di 15 ossa del viso e i quaternioni di 20. Il delta è costante nel
tempo per un Sim (un solo buffer in 25 s di registrazione, 125 ossa con un delta). Il registratore lo scarica
(blocco `ADD `, formato 4); `engine/pose.py: add_deltas` lo applica e `python tools/additive.py <rec>` lo confronta
con l'uscita del nodo: 2092 valutazioni, posizione e scala identiche al bit, quaternione entro 1,8e-7 (il gioco
usa `rsqrtps` con un passo di Newton, il motore la radice esatta).

**Da dove viene il buffer** (`FUN_005d7c10`, `engine/bodyshape.py`, `python tools/bodyshape.py <rec>`). Tutto in
SSE, float32 operazione per operazione:

1. *Delta degli slot dei capi* (`FUN_005d45f0`). Ogni capo (CASP) nomina cinque BOND nella sua lista dei delta
   d'osso: normale, poi le quattro forme del corpo (`MorphWeightA..D` della SimOutfit, +0x2D8..+0x2E4 del
   costruttore). Per osso, in ordine di rig: `acc = (bond.pos − riposo.pos) · peso + acc`. Il peso normale è
   `1 − (((a + b) + d') + c)` con `d' = min(1 − a, d)`; le forme entrano solo con peso > 0. Il delta del capo
   sostituisce quello tenuto finora solo se più lungo (`(z² + y²) + x²`, strettamente): per ogni osso vince il
   capo che lo sposta di più (le scarpe il dito del piede, i pantaloni il ginocchio).
2. *Modificatori del viso* (i `Blends` della SimOutfit: risorse FACE, per gli animali anche 0x93D84841 con la
   stessa forma). Ognuno dà le VPXY delle voci che hanno età e sesso del Sim e la sua specie, e da lì le BOND. La
   specie è un campo (0xF00: umano 1, cavallo 2, gatto 3, cane 4, cane piccolo 5), non bit; nelle voci umane vale
   0. Le chiavi contano anche il gruppo: Animali & Co rimette la stessa istanza FACE, VPXY, BOND o CASP nel
   gruppo 0x48000000 con le voci per gli animali. Per osso, nell'ordine della lista: `pos += b.pos · q`, `quat += b.quat · q`,
   `scala += b.scala · q`, con q la quantità del cursore (anche negativa) e quaternione e scala che partono da 0.

Verifica senza conoscere il vestito: lo strumento cerca capi e pesi. Le risorse vanno lette anche dalle mod,
perché i Sim indossano capi personalizzati. Risultati, tutto il resto è viso:

- Pablo (adulto maschio): quattro capi con forma (0, 135, 86, 0)/256 danno **217 ossa su 257 identiche al bit**;
  le altre 40, del viso, tornano entro 5e-9 con quantità per lo più n/256.
- Samuel Oak (anziano maschio): 225 ossa al bit, viso entro 5e-8.
- La bambina della scena `child`: 224 ossa al bit, con un capo di una mod; viso entro 3e-8. Per ricostruire il viso al
bit servono i valori veri: la sonda scrive alla partenza, per ogni Sim, un marcatore
`outfit <id> <età|sesso|specie> <A> <B> <C> <D> parts … blends …` (float come bit esadecimali). Con quello
`tools/bodyshape.py` ricostruisce il buffer e `tools/compare.py` lo usa al posto di quello registrato. Registrazioni
del 2026-12-11: **identico al bit su ogni osso** per Pablo (257), il bambino della scena `child` (257), il cane
(215) e il gatto (215). Il marcatore dà solo l'istanza di capi e modificatori: di un modificatore il motore prende
la copia che ha voci per il Sim, di un capo quella del primo pacchetto (sempre giusta finora).

**Nodo IK** (`FUN_00550920`, risolutore `FUN_0057d990`; `engine/ik.py`, `python tools/ik.py <rec>`): 2092
valutazioni per ciascuno dei due nodi, uscita identica al bit su tutte le ossa. Per arrivarci il motore lavora in
float32 nell'ordine di operazioni del gioco e usa le istruzioni `rsqrtss`/`rcpss` del processore
(`engine/f32.py`). Regole:

- **Catene del rig** (voci da 0x4C byte: ossa, 11 ossa `Info`, palo, `slotInfo`, `slotOffset`, numero di ossa a
  +0x48). Il numero è 0 nei rig dei Sim: al caricamento (`FUN_0057b8f0`) il gioco lo sostituisce con la distanza
  tra il primo osso della catena e l'ultimo osso che ne discende (auRig: braccia 28, gambe 22, radice 214). Dopo
  ogni catena il nodo ricostruisce le ossa `primo .. primo + numero - 1`: l'ultimo discendente tiene la matrice
  vecchia.
- **Ordine:** per primo osso; una catena con un bersaglio su uno slot del Sim stesso viene dopo la catena sotto cui
  sta quello slot (intervallo `[primo, primo + numero]`). Esempio: il braccio destro che punta a
  `b__L_Hand_slot` è risolto dopo il sinistro e legge la mano già spostata.
- **Bersaglio:** una richiesta per catena, con un gruppo per clip e un bersaglio per ogni bersaglio IK pesato della
  clip. Conta solo un peso > 0 e > 2^-16. Bersaglio senza oggetto o senza slot: già nello spazio modello del Sim.
  Bersaglio su uno slot: posizione = posizione dello slot (quella del bersaglio non si usa), quaternione =
  normalizza(slot ⊗ bersaglio). Miscela pesata con il segno dell'emisfero, normalizzazione, poi lo scostamento del
  gruppo (`slotOffset` della clip): posizione ruotata e sommata, quaternione moltiplicato e normalizzato due volte.
  Le norme sommano a coppie, `(w² + y²) + (z² + x²)`, con rsqrt e due passi di Newton.
- **Catena di tre ossa:** soluzione analitica con il palo; due rotazioni ad arco (`FUN_0057d380`), il coseno è
  `dot * ((2 - r*s) * r)` con `s = sqrt(|a|²|b|²)` e `r = rcp(s)`, in quest'ordine; poi l'ultimo osso prende la
  rotazione del bersaglio.
- **Catena di un osso** (radice): posizione = bersaglio portato nel genitore con l'inversa per cofattori
  (`FUN_00562220`), poi la rotazione del bersaglio come sopra.
- **Bersaglio su uno slot di un altro oggetto** (`foreign_frame`; scena del computer, 1594 valutazioni a 0): il
  nodo chiede il componente dell'oggetto al contesto (+0x48); se non lo trova il bersaglio è saltato. Posizione:
  origine dello slot per la matrice mondo dell'oggetto, `s.w*W3 + ((s.x*W0 + s.y*W1) + s.z*W2)`, più la posizione
  del Sim per -1, poi ruotata con l'inverso del quaternione mondo del Sim (`t = q×v + w·v`, `(q×t)*2 + v`).
  Quaternione: `unit(inv ⊗ unit(Qoggetto ⊗ unit(Qslot ⊗ bersaglio)))`, i quaternioni presi dalle matrici.
- **I record del nodo clip** (lato simulazione, `FUN_005695a0`; `engine/clip.py: ik_table`,
  `engine/iktargets.py: clip_records`, `python tools/cliprecords.py <rec>`): la risorsa del clip ha una tabella IK
  (secondo scostamento dell'intestazione) con, per catena, bersagli `{N, attore, slot}` (due nomi da 512 byte). I
  record seguono quell'ordine: oggetto = quello legato all'attore Jazz con quel nome (`SetActor` del driver che
  suona il clip: `x` il Sim, `computer`, `chair`...), slot = indice dell'osso con quel nome nel rig dell'oggetto,
  N com'è. Un clip suonato fuori da Jazz (le scale, `a2o_stairs_up_*`, del percorso) ha ogni attore (`y`, `z`,
  `x1`) sul Sim stesso. Su tutte le registrazioni nessun record diverso; restano sconosciuti i legami fatti prima
  della registrazione (`chairLiving` del divano) e il rig di un oggetto mai disegnato con una posa. Non visti:
  gli `slots` e i `suffixes` del nodo Play, che riassegnano i bersagli.
- **Dal clip ai gruppi** (`FUN_0054e950`; `engine/iktargets.py`, `python tools/iktargets.py <rec>`): 51.200
  valutazioni di nodi clip su tutte le registrazioni, tabella identica al bit. Il nodo clip ha per catena 11 record
  `{id oggetto, osso dello slot, N}` (+0x28, 0x10 byte ciascuno), scritti dal lato simulazione. Per catena un
  gruppo: scostamento = osso `slotOffset` del clip, peso 1 se la catena ha quell'osso, maschera = osso `slotInfo`.
  Un record con oggetto e slot diventa un bersaglio se l'osso `Info<N+1>` ha posizione z **positiva** (per la
  maschera d'ossa del clip, se c'è): la soglia 2^-16 della specifica vale solo nel nodo IK, mentre il nodo clip
  tiene anche 5,2e-8 (computer). Peso = quella z, rotazione = quella dell'osso Info, posizione 0. **Bersagli
  mondo:** se il rig ha `world_offset` e il record nomina il Sim stesso con slot `rootWorld`, `L_footWorld` o
  `R_footWorld`, il bersaglio è quell'osso del clip, più il buffer additivo (posizione e scala sommate,
  quaternione sommato e normalizzato con `rsqrtss` e un passo di Newton, norma `((w² + y²) + z²) + x²` sopra
  1e-12), composto con `world_offset` (`FUN_0054cbf0`), su oggetto 0 e slot -1: dove il clip mette radice e piedi.
  Non visto: il bersaglio scartato perché il gioco non trova l'oggetto.
- **Dai clip al nodo IK** (`engine/iktargets.py`: `mix_in`, `blend_in`; `python tools/iktargets.py <rec>`
  costruisce la tabella dal basso col solo motore e la confronta a ogni nodo). Il miscelatore copia la tabella di
  ogni strato (`FUN_0057e880`) **prima** che lo strato consumi il peso rimanente: il gruppo senza osso `slotInfo`
  è scartato; peso del gruppo = peso dello strato (+0x1C) per il rimanente e per la maschera dello strato
  all'osso `slotInfo`; peso di ogni bersaglio = rimanente e maschera all'osso Info, poi il peso dello strato; la
  somma dei bersagli è rifatta in ordine (`FUN_00574960`), e il gruppo entra solo con peso e somma positivi
  (`FUN_005754c0`, che somma il suo peso al totale della catena). La miscela di due clip (`FUN_0057ea50`)
  moltiplica solo il peso dei gruppi per quello del figlio (+0x20). Additivo, sguardo, i due IK, FC2678 e FC2604
  passano la tabella del figlio. Su tutte le registrazioni identiche al bit: 51.200 nodi clip, 38.734
  miscelatori, 10.001 miscele di due clip, 35.451 nodi IK. Con questa tabella e gli slot di `engine/slots.py`,
  `tools/compare.py` dà ancora 0 su ogni albero di tutte le registrazioni (anche sugli abbracci, dove prima si
  fermava per un bersaglio non registrato).
- **Che cos'è lo slot** (`engine/slots.py`, `python tools/slots.py <rec>`): l'indice di un osso del rig
  dell'oggetto, non uno slot della RSLT. La matrice dello slot (`comp->vt[0x2C]`) è quella dell'osso, nello spazio
  del modello, nell'ultima posa con cui l'oggetto è stato disegnato prima dell'aggiornamento. Per un oggetto che si
  aggiorna più tardi nello stesso fotogramma è quindi la posa del fotogramma prima. Un oggetto non ancora disegnato
  con una posa (il divano, la sedia prima di muoversi) sta nella posa di riposo del rig. Esempi: `b__Glasses_slot`
  (0x6B) del Sim per lo sguardo, le ossa `*Target_slot` dell'altro Sim negli abbracci, `sit_template_01` (3) e
  `_IKtarget_sitTemplate_butt_01` (8) del divano (rig 2BAC7EFA26B6BA83 e altri uguali). Su tutte le
  registrazioni circa 85.000 bersagli identici al bit, nessuno diverso; 9 nel primo aggiornamento di una
  registrazione restano sconosciuti (il Sim si animava già prima e quella posa non è registrata).
- **Peso del nodo** (`smooth`, `weigh`; scena del trasporto, 641 valutazioni a 0). A ogni valutazione il peso
  voluto (+0x24), tenuto in 0,5..1,5, è avvicinato a partire dal peso precedente (contesto +0x90) di al più
  `dt * 5`, poi tenuto in 0,5..1; il risultato torna nel nodo e va nel contesto a +0x110. Se il byte +0x28 del
  nodo è acceso e il peso non è 1, il bersaglio cambia prima della soluzione. Catene 2 e 3 del rig (gambe): la
  terza coordinata diventa `bacino + (bersaglio - bacino) * peso` (bacino = `b__Pelvis__` nello spazio modello, 0
  se l'osso manca), e **al palo** si somma lo stesso `(bersaglio - bacino) * peso` (non lo spostamento del
  bersaglio); se il contesto ha +0x114 > 0 lo si toglie dalla seconda coordinata del bersaglio. Catena 4 (radice,
  o la 0 di un rig con una sola catena) con peso < 1: terza coordinata per il peso. Costanti a `0x1150620..34`.

**Nodo sguardo** (`FUN_00559360`; `engine/lookat.py`, `python tools/lookat.py <rec>`): 2092 valutazioni, stato
nel contesto e ossa identici al bit. Lo stato passa da un aggiornamento all'altro come quello degli altri nodi
(sotto, "Contesto di valutazione"). Il bersaglio: lo slot su un oggetto disegnato si trova come quello dell'IK
(`engine/slots.py`), la matrice di mondo dell'oggetto è dove il percorso lo mette al momento (un Sim che cammina e non
viene più disegnato è altrove rispetto all'ultima posa). Cambia solo i quaternioni di `b__Neck__`, `b__Head__`, `b__LeftEye__` e
`b__RightEye__`. Le ossa sono cercate per nome al caricamento del rig (`FUN_0057b6e0`: `b__Spine1__` a rig+0xBC,
collo +0xC0, testa +0xC4, il padre della testa +0xC8, `b__EyeArea__` +0xCC, occhi +0xD0 e +0xD4, `b__Neck0..3__`
+0xD8..+0xE4; senza uno dei primi cinque il nodo usa `FUN_00556550`, se c'è `b__Neck0__`: i rig di cane e gatto,
sotto). Passi:

- **Stato:** il nodo legge dal contesto bersaglio (+0x60), peso (+0x70), imbardata, beccheggio e rollio
  dell'aggiornamento prima (+0x78, +0x7C, +0x80) e scrive quelli nuovi a +0xE0, +0xF0, +0xF8, +0xFC, +0x100
  (+0xF4: quanto l'animazione gira già la testa).
- **Bersaglio:** id oggetto 0 = nessuno: il bersaglio resta quello di prima e il peso scende di `dt / 0,5`. Con
  un oggetto il peso sale di `dt / 0,5` (limitato a 0..1) e il bersaglio è, in spazio mondo, la traslazione della
  matrice dello slot portata nella matrice dell'oggetto, più lo scostamento del nodo (+0x30) ruotato con
  l'oggetto. Senza slot e senza scostamento (scene sit e computer, a 0) resta l'origine
  dell'oggetto, ma la seconda coordinata diventa `((min.x*W0.y + W3.y) + min.y*W1.y) + min.z*W2.y` più
  `(max.y - min.y) * 0,75`, con min e max del riquadro dell'oggetto (componente +0x50 e +0x60, nel `TGT ` dal
  formato 5; senza riquadro il motore rifiuta).
- **Angoli:** direzione dall'osso `b__EyeArea__` al bersaglio, portata nello spazio modello; imbardata e beccheggio
  sono gli angoli tra l'avanti (+z) della testa e quella direzione, schiacciati sui piani XZ e YZ, limitati a 65°
  e 20°. Un beccheggio positivo si riduce fino a un decimo con il quadrato di `|imbardata| / 65°`.
- **Dissolvenza:** `k = min(1, |d| * 2/π)`, con `d` l'angolo tra l'avanti della testa e quello di `b__Spine1__`
  corretto con la differenza che hanno a riposo: più l'animazione gira la testa, meno lo sguardo conta (angoli
  moltiplicati per `1 - k`, peso al massimo `1 - k`).
- **Inseguimento** (`FUN_0055e1a0`): ogni angolo si avvicina al valore voluto di al più `dt / 0,6 * 2 * limite`.
- **Rollio:** voluto = `-segno(f) * (1 - |f|) * 10°` con `f = imbardata / 65`, mai meno di quanto la testa è già
  inclinata da quella parte; il nodo applica la differenza inseguita.
- **Ossa:** collo = locale ⊗ beccheggio/2 attorno a x ⊗ imbardata/2 attorno all'asse y del modello portato
  nell'osso; testa uguale (dopo aver ricostruito il collo) più il rollio attorno a z. Ogni osso è miscelato con il
  vecchio per il peso: slerp, o lerp normalizzato sotto i 5°.
- **Occhi** (`FUN_005556f0`, `FUN_00556070`): rotazione dall'avanti dell'occhio al bersaglio, al più 30°,
  miscelata con lo stesso peso.
- **Aritmetica:** norme e prodotti scalari dei quaternioni a coppie, `(w² + y²) + (z² + x²)`; quelli dei vettori
  `(z² + y²) + x²`; rsqrt con uno o due passi di Newton secondo il punto; inversa con `rcp` e due passi.

**Sguardo degli animali** (`FUN_00556550`, `engine/lookat.py _pet`; cane e gatto in formato 9: 685 + 1044 nodi, stato
e ossa identici al bit). Stesso bersaglio, stesso peso e stesso stato nel contesto dell'umano; cambia il corpo:
- **Dissolvenza:** come l'umana (giro di riposo da `b__Spine1__` alla testa, poi l'angolo fra i due avanti +z),
  ma la tripla usa il prodotto vettoriale normalizzato (due passi di Newton).
- **Direzione:** dal punto medio dei due occhi al bersaglio, portata nello spazio della testa; il giro più breve
  dall'asse x (l'avanti di testa e occhi negli animali) a quella direzione (`FUN_007d2d60`).
- **Angoli di Eulero** (fpatan e asin dell'x87; poli a ±0,499 della norma): banco, direzione, assetto del giro
  voluto, della testa e di `b__Spine1__`, riportati in -π..π con `fmod(a ± π, 2π) ∓ π` a 24 bit. Beccheggio = assetto
  voluto tenuto fra `-35° - assetto della testa` e `65° - assetto della testa`, imbardata = direzione voluta fra
  ±70° meno (direzione della testa − quella della spina), rollio = banco voluto fra ±10° meno il banco della testa;
  gli intervalli si allargano sempre fino a comprendere 0 (`DAT_011502c4..d0`, letti dall'eseguibile).
- **Inseguimento:** come l'umano, limiti 100°, 140°, 20°; niente rollio "contro l'imbardata".
- **Ossa:** `b__Neck0__`..`b__Neck3__` e la testa, ciascuno: locale ⊗ (beccheggio · 0,2 attorno a z) ⊗ (imbardata ·
  0,2 attorno all'asse y del modello portato nell'osso); `b__Neck3__` e la testa anche ⊗ (rollio · 0,5 attorno
  all'asse z del modello portato nell'osso). Miscela col peso come l'umano; dopo ogni osso si ricostruisce il
  tratto fino al successivo.
- **Occhi** (`FUN_00555bb0`, `FUN_005562e0`): gli stessi dell'umano con l'avanti su x.

**Miscela di due figli** (`FUN_0054d380`; `engine/blend.py`, `python tools/blend.py <rec>`): 193 valutazioni,
25.757 ossa scritte, differenza massima 0. Una posa porta una **maschera** facoltativa, un float per osso
(RigPose +0x3C, il vettore sta a +0x70E0; nullo = tutte le ossa valgono). La mette il nodo clip dalla sua maschera
di tracce: risorsa 0x033260E3 (`TkMk`) in `Game/Bin/Jazz/JazzData.package`, chiave a +0x3A8 del nodo; file RCOL
con un blocco `TkMk`: `u32` versione, chiave del rig (16 byte), 36 byte, poi un float per osso nell'ordine del
rig. Le clip di espressione (`a_expressions_*`) ne hanno una (0BAF26EFDF41AB63, 149 ossa a 1 su 257), le clip del
corpo nessuna. 33E02B1D la mette a 0 ovunque, 06B264EA passa quella del figlio.

Con i figli A e B (ordine della lista) di peso wA e wB (nodo +0x20):

- maschera in uscita, se almeno un figlio ne ha una: `clamp01(wB * mB + wA * mA)`, quella che manca vale 1;
- il nodo scrive solo le ossa con il bit 0x20 nel flag del rig (tutte tranne gli slot, che hanno 0x40) e con
  maschera in uscita > 0: posizione e scala `A + (B - A) * wB`; rotazione uguale sulle quattro componenti
  (`A - (B + A) * wB` se il prodotto scalare non è positivo), normalizzata con rsqrt e due passi di Newton;
- le altre ossa non vengono toccate: la posa in uscita tiene quello che c'era nel buffer, che non è un dato
  (23.844 ossa nella registrazione). Era questo il «da 82 a 167 ossa differiscono».

**Corpo nel flusso** dei nodi IK e sguardo: IK = `u8` (+0x28), `u8` (+0x29), `f32` (+0x24, peso che il nodo
insegue nel tempo con `dt`); sguardo = `vec3` (+0x30), `u64` (+0x40), `u32` (+0x48). Stanno tutti nei primi 0x400
byte del nodo, già registrati. L'IK legge anche la tabella dei bersagli della posa (+0x44: 6 voci da 0x3020 byte,
riempite dai nodi clip con i record delle catene IK) e le catene IK del rig (`rig + 0xAC`, voci da 0x4C byte).

**Clip di espressione** (`a_expressions_*`): nessuna regola in più oltre alla maschera. Lo scarto che si vedeva
(fino a 8e-2 sul viso, un quanto di compressione sul corpo) era un mod che sostituisce le clip
(`Mods/Overrides/.../simbouquet_OVERRIDE_TSMtoTS3_FacialExpressions.package`): il gioco carica prima i pacchetti
del giocatore, quindi `engine/pkg.game()` ora fa lo stesso (cartella `Mods`, `Overrides` per prima; `TS3_USER`
per un'altra cartella utente). Con la clip giusta il nodo torna come le altre (quaternione 3e-7).

**Ossa non definite:** sei slot (`b__L_frontCalfTarget_slot`, `b__Glasses_slot`, `b__L_BackShoulderTarget_slot`,
`b__L_carry_slot`, `b__R_carry_slot`, `b__R_ThighTarget_slot`) hanno NaN nella posa locale finale.

`python tools/frameblend.py <rec>` controlla gli ultimi due passi.

## Posa e contesto

RigPose (0x19B30 byte): +0x30 rig, +0x34 LOCAL, +0x38 MODEL, +0x52 numero di ossa (u16), +0x19B10 delta della
radice. Ogni osso 0x30 byte: posizione (vec4), quaternione (x, y, z, w), scala.

Contesto di valutazione: +0x00 matrice mondo dell'oggetto, +0x40 rig, +0x44 componente, +0x48 ricerca degli
oggetti per id (`vt[0](idLo, idHi)` rende il componente), +0x4C buffer additivo, +0x50 dt, +0x54 flag, +0x60 stato
dei nodi dell'aggiornamento precedente, +0xE0 stato scritto da questo aggiornamento (stessa disposizione, 0x80
byte dopo), +0x160 byte "stato scritto". L'IK legge il suo peso precedente a +0x90 e scrive il nuovo a +0x110; lo
sguardo legge +0x60..+0x80 e scrive +0xE0..+0x100; il heading legge l'angolo a +0x9C e lo scrive a +0x11C, e negli
animali l'angolo laterale a +0xA0 e a +0x120.

Come passa lo stato (misurato su IK, heading e sguardo, su tutte le registrazioni; `tools/compare.py` lo usa):

- ogni nodo di un aggiornamento legge lo stato lasciato dall'ultimo nodo dello stesso tipo nell'aggiornamento
  precedente dell'oggetto; i nodi dello stesso aggiornamento non si vedono a vicenda;
- la metà "scritta" riparte da 0 in ogni aggiornamento che valuta un albero, quindi se nel precedente il nodo non
  c'era (il heading compare e scompare) lo stato è 0;
- un aggiornamento con sole pose in cache non valuta alberi e lascia il contesto com'è: conta come se non ci fosse.

## Campionamento della clip (identico al bit)

Con il tempo letto dal nodo, l'uscita del nodo clip è riprodotta da `engine/pose.py` (`sample`) su tutte le ossa e
tutte le componenti (posizione, quaternione, scala): differenza 0 su 2.710 valutazioni di 12 clip
(`python tools/clipnodes.py <rec>`). Il campionatore del gioco è `FUN_00586760`, le chiavi le decodifica
`FUN_00585df0`. Regole:

- `inv = 1 / durata del fotogramma`; fotogramma = `trunc(inv * t)`; alfa = `inv * (t - fotogramma * durata)`,
  limitata a 0..1. Questa parte gira sulla pila x87, che Direct3D tiene a precisione singola: ogni passo è
  arrotondato a float32 (in doppia precisione restano scarti fino a 3e-6);
- ogni curva dà due valori, al fotogramma (A) e al successivo (B): A è l'ultima chiave non oltre il fotogramma; B è
  la chiave dopo se cade entro il fotogramma successivo e non ha il bit 0x80 (nessuna sfumatura), altrimenti B = A.
  Quindi un fotogramma senza chiave ripete la chiave precedente e si interpola solo nell'ultimo fotogramma prima
  di una chiave;
- valore di una chiave: `float(grezzo) * segno * k` con `k` = 1/1023 o 1/4095 come costante float32, poi
  `scala * v + offset`; i bit 0x10, 0x20, 0x40 dei flag danno zero, i soli segni, (0, 0, 0, ±1). I formati
  0x09-0x11 non hanno chiavi (costanti 0, 1 o identità, poi scala e offset);
- posizione e scala: `(B - A) * alfa + A`;
- quaternione: se tutte le componenti di A e di B sono entro 2^-16, A e B diventano l'identità; poi la stessa
  formula del nodo che sfuma due fotogrammi (arco corto, due passi di Newton), anche quando si cade su una chiave.

Non letti: i decodificatori dei formati 1-8 (`engine/clip.py` elenca quelle curve in `Clip.skipped`; nessuna nella
registrazione di riferimento) e le curve di morph (tipo 7).

## Tracce: chi scrive i nodi dei clip (identico al bit)

Il componente di animazione di un oggetto tiene una traccia per priorità (10000 corpo, 15000, 17500 viso…); ogni
traccia è una sequenza di controller (`engine/sequence.py`). È la sequenza a decidere quale clip c'è nell'albero, a
che tempo e con che peso: dati le richieste (`Play`, `Stop`) e i passi, il modello riscrive i sottoalberi del gioco.

- **Richiesta** (0x93EBB0): priorità, controller, modo (0 in coda, 1 come prossimo: svuota la coda, 2 subito),
  sfumatura in entrata e in uscita (−1 = non data), byte «tiene l'ultima posa». Una traccia vuota parte subito in
  ogni modo.
- **Partenza** (FUN_00566f30): secca se la sfumatura in entrata è ≤ 0, oppure se la traccia è vuota e non ha il
  flag 0x10; la traccia principale di un Sim (10000) non lo ha, le altre sì e quindi entrano sfumando dal nulla.
  Altrimenti transizione da ciò che c'era; se una transizione è già in corso, è lei la sorgente (blend annidati).
- **Passo** (FUN_00567e60): la sfumatura è il minimo tra l'uscita del clip corrente e l'entrata del prossimo (solo
  quelle date), tagliata a quanto resta del giro corrente; quando il resto ≤ sfumatura parte la transizione. Senza
  un prossimo, solo le tracce con flag 0x10 sfumano verso il nulla. Un clip in ciclo con qualcosa in coda finisce
  il giro in corso. Una posa tenuta (nodo `Leaving`) viene sostituita senza sfumatura.
- **Transizione**: peso += dt / durata, tra 0 e 1; scrive la sorgente solo se 1 − peso > 0 e la destinazione solo
  se peso > 0: con tutte e due un nodo Blend, con una sola quel nodo con il suo peso.
- **Clip** (FUN_00569250): tempo locale += dt, e a fine giro −= durata se deve ripetere. Il campo `step` del nodo
  sono i secondi passati dall'ultima scrittura dell'albero; per i clip che spostano l'oggetto (byte +0x5FB del
  controller) è il passo stesso a scrivere l'albero, e nel nodo registrato resta 0.
- Le tracce ferme (niente in coda, niente in corso) vengono tolte all'inizio del passo (FUN_00584160).

Verifica: `python tools/sequence.py <file.ts3rec> <id oggetto>` rifà richieste e passi registrati (formato 7) e
confronta con l'albero del gioco nodi, chiave, tempo, `step`, specchio, maschera e pesi. Sulla registrazione «sit»:
464 fotogrammi su 464 uguali dal primo clip della sedia in poi. Prima il Sim cammina: quei controller (percorso,
Reset) non sono clip e non si replicano, si registrano.

## Dalle tracce all'albero intero (`engine/simtree.py`)

L'albero di un fotogramma è il mixer delle tracce (strati dalla priorità più alta) dentro una catena fissa per tipo
di oggetto (Sim, animale, oggetto: vedi sopra). Ogni nodo della catena pesa 1. I campi:
- nodi IK: +0x24 peso desiderato (1 tranne nelle clip di camminata e svolta, dal routing), +0x28 (0 o 1), +0x29 0;
- sguardo: +0x30 sempre zero, +0x40 l'oggetto guardato, +0x48 uno slot del suo rig o −1;
- animali: FC2848 e FC29A8 con +0x30 = 32, +0x34 la specie (0x300 gatto, 0x400 cane), +0x28 l'id dell'oggetto
  stesso, +0x38 = 0, e FC2848 +0x40 quattro byte 0; respiro +0x30 = 1, +0x34 la specie | 0x20 (gatto) o 0x40 (cane);
- nodo `Leaving`: +0x40 rotazione identità, +0x30 zero;
- clip: flag (chiave, maschera, specchio), chiave tipo-gruppo-istanza, maschera, tempo, `step`, e i record IK:
  per catena della tabella IK della clip (oggetto legato all'attore, osso dello slot nel suo rig, N); una clip senza
  tabella scrive `[[(0, −1, −1)]]`.
- Gli attori sono quelli del driver che ha suonato la clip: fra i driver che legano uno degli attori della tabella
  all'oggetto stesso, quello che lega più attori della tabella, a parità l'ultimo legato. Nell'abbraccio due
  driver sociali legano x e y in modo opposto. Senza un driver del genere (clip fuori da Jazz, o driver acquisito
  prima della registrazione) ogni attore è l'oggetto stesso.

Verifica: `python tools/simtree.py <file.ts3rec> <id oggetto>`. Nei fotogrammi in cui `tools/sequence.py` dà gli
strati, l'albero costruito è il record TREE campo per campo. Su sit, frigo, i due abbracci, i due bambini, gatto e
cane (17 oggetti in tutto, da 400 a 580 fotogrammi ciascuno) non c'è nessuna differenza. I soli ingressi che
mancano, nella seduta `182612_sit`, sono un attore legato prima della registrazione (`chairLiving`) e il rig del
divano, mai disegnato in posa.

## Dal nodo Play di Jazz alla richiesta (FUN_007f8dc0)

`engine.jazz.request` dà, per un nodo `Play`, la richiesta che il gioco fa alle tracce dell'attore:

- **priorità**: quella della macchina, o quella del nodo con il flag 4;
- **sfumatura in entrata**: quella del nodo; **in uscita**: solo con il flag 0x100, altrimenti non data (−1); uno 0
  vale «non data»;
- **giri**: per sempre con il flag 2, altrimenti uno (dalla versione 0x104 del nodo; prima lo dice il clip);
- **interrompibile** (byte +0x5FA del controller): flag 0x80;
- **posa tenuta**: flag 0x8000, e sempre sulla traccia 10000 di un Sim;
- **specchio**: lo stato dell'attore, che i nodi «operazione sull'attore» (operazione 1) accendono e spengono
  attorno al `Play`.

Verifica: `python tools/jazzplay.py <file.ts3rec> <id oggetto>`; sulla registrazione «sit» 12 richieste su 12. Gli
altri clip del Sim (espressioni del viso sulla 17500, idle) non stanno in nessuna macchina: arrivano da altri
sistemi. Il modo (in coda o subito) e il tick di ogni play li dà il driver (`engine/driver.py`, `docs/jazz.md`).

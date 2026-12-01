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
  nodo B3F291F8 che la copia.

Conseguenza: **il tempo di clip non scorre in modo continuo**. Ogni albero porta il tempo di clip del suo
fotogramma di simulazione (sempre un multiplo di 1/30 s, a meno dell'arrotondamento float32); la posa disegnata è
la miscela di due pose intere secondo `interp`.

## Flusso

Oggetto flusso: `int[0]` = cursore negativo (0 a fine dati), `int[3]` = base di lettura; il prossimo byte è a
`base + 1 + cursore`. Record di un oggetto: `u32 size`, `u32 flags` (bit 0 = c'è un albero), poi l'albero.

Nodo: `u32 tipo` (letto da chi lo crea), `f32 peso`, corpo del tipo (`vt[8]`), `u32 nFigli`, poi i figli.

Corpo del nodo clip (53DEEC77): `u8 flags` (bit 0 = chiave 1, bit 1 = chiave 2, bit 2 e 3 = due flag), le chiavi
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
| FC21A0 | 33E02B1D | 54D210 | reimposta la posa (`FUN_005744a0`) |
| FC21CC | D3DFC020 | 54D380 | miscela due figli (sfumatura tra clip) |
| FC21F8 | D4E4CCF8 | 54DAF0 | miscela i due fotogrammi di simulazione |
| FC224C | 53DEEC77 | 54E950 | **clip**: chiave a +0x398, seconda chiave a +0x3A8, tempo a +0x3C0, passo a +0x3C4 |
| FC22B0 | 9419C8AB | 54F360 | |
| FC2330 | F3F23A79 | 550920 | IK |
| FC238C | 93DFFDC3 | 554CA0 | miscelatore |
| FC23EC | 87EB0331 | 559360 | |
| FC247C | 060D998E | 55BE00 | |
| FC24A8 | 065F6BC2 | 55CC70 | |
| FC2554 | B3F291F8 | 55D2E0 | posa in cache di un fotogramma |
| FC25D8 | 06662B00 | 55D4B0 | |
| FC2604 | 06B264EA | 55DCB0 | sopra una clip che sta uscendo (peso che scende) |
| FC2678 | 073BB514 | 55E8A0 | |
| FC2848 | 0B1DC7DC | 562970 | |
| FC2950 | 0BB6D0A5 | 5655E0 | |
| FC29A8 | 0BFF764E | 565980 | |

In registrazione compaiono anche le vtable FC3488 e FC3448 (sottoclassi che riusano una delle valutazioni sopra):
sono la radice dell'albero di un fotogramma e il nodo sotto 87EB0331.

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

## Posa e contesto

RigPose (0x19B30 byte): +0x30 rig, +0x34 LOCAL, +0x38 MODEL, +0x52 numero di ossa (u16), +0x19B10 delta della
radice. Ogni osso 0x30 byte: posizione (vec4), quaternione (x, y, z, w), scala.

Contesto di valutazione: +0x00 matrice mondo dell'oggetto, +0x40 rig, +0x44 componente, +0x4C buffer additivo,
+0x50 dt, +0x54 flag.

## Campionamento della clip (verificato)

Con il tempo letto dal nodo, l'uscita del nodo clip è riprodotta da `engine/pose.py` (modo `hold`) su tutte le ossa
con una curva, dita, slot e `footInfo` compresi: differenza peggiore 3e-6 in posizione e 1,5e-6 sui quaternioni,
mediana 4e-8 (`python tools/clipnodes.py <rec>`). Regole:

- un fotogramma senza chiave ripete la chiave precedente; si interpola solo nell'ultimo fotogramma prima di una
  chiave (lerp per le posizioni, nlerp sull'arco corto per i quaternioni);
- ogni quaternione campionato viene normalizzato, anche quando cade esattamente su una chiave.

Ancora fuori: le clip di espressione (`a_expressions_*`), dove l'uscita del nodo differisce fino a 0,3 sui
quaternioni delle ossa del viso.

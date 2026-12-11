# TS3Renderer

Strumento offline per implementare correttamente le animazioni di The Sims 3 tra Sim, creature e oggetti: registra
dal gioco vero le pose di ogni attore, le riproduce con una replica della pipeline di animazione del motore e le mostra
e misura senza aprire il gioco.

Stato: F1 completa e verificata in gioco. F2 in corso: la clip pura sul corpo del Sim coincide con il gioco (0,1-0,2 cm, 0,3-0,6°), vedi `docs/motore.md`. Design in `docs/spec/2026-12-01-design.md`, registratore in `docs/registratore.md`. F3 in corso: il driver Jazz riprodotto (`engine/driver.py`) coincide col gioco in play, turni e aggiornamenti su 45 driver di sette registrazioni (sedersi, viso, idle, frigo, trasporto, tre abbracci, uno con un bambino, clip di oggetti), anche con le varianti d'età dei clip e con i clip suonati prima della registrazione, vedi `docs/jazz.md`; ultimo passaggio di consegne in `docs/handoff/2026-12-11-f4-ik-slot.md`. Verso F4 (usare il motore sulle mod): l'IK verso gli oggetti si calcola ora dalle sole risorse e dalle chiamate Jazz, identico al gioco su tutte le registrazioni (slot = ossa del rig dell'oggetto, tabella IK dal clip fino al nodo IK, `engine/slots.py`, `engine/iktargets.py`). La forma del corpo (buffer additivo) si calcola dai capi e dai cursori del viso (`engine/bodyshape.py`): ossa del corpo identiche al bit, viso entro 5e-8 finché la sonda non registra i valori veri.

## Regole
- Con l'utente si parla in italiano; codice, commenti e commit in inglese.
- Git solo locale: niente remote.
- Nessuna risorsa del gioco nel repo: si legge dall'installazione (`D:\Giochi\Electronic Arts\The Sims 3`).

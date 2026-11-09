'use strict';
/* Every fixed sentence of the card-safety screens lives in this one table, so the wording review touches one file (card-safety spec 7.5).
   Sentences that depend on a count or a name come from the server (clearance.py / clipmeta.py / gaps.py); these are the ones the page itself writes.
   Never "format" as something the app does: "Cleared to format" is a state people signed. US spelling. */
window.SAFE_T = {
  lead: 'This only records that people checked this card. Nothing here formats or erases anything.',
  help: 'Safe to eject means both copies are verified. Cleared to format in the camera means people also checked the card and signed. This app never formats a card.',
  states: { can_sign: 'Not cleared', blocked: 'Cannot clear yet', cleared: 'Cleared', invalid: 'No longer valid', disputed: 'Disputed', withdrawn: 'Withdrawn', legacy: 'Before checks' },
  signHint: 'To sign off: ',
  signConfirm: 'Confirm: cleared to format in the camera',
  roSign: 'Sign on the Mac the cards are plugged into.',
  fenced: 'This Mac is fenced. Sign on the active Mac.',
  stale: 'Something changed while you were looking. The list is updated; your names and ticks are kept.',
  noGap: 'Choose Explain on a gap to say what happened.',
  decodeEjectAsk: 'The decode check is still running. Eject anyway?',
  dayNote: 'Nothing here blocks the day from closing. It is a list of what is still open.',
  cardsNote: 'Card sizes were never used, so that field was removed. Name the cards you expect instead.',
  cardsLater: 'This list appears after the first card of the day is offloaded.',
  noSync: 'Sync status is not available.'
};

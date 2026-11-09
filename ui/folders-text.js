'use strict';
/* PROJECT FOLDERS: every fixed sentence in one table (spec v2 section 15, US spelling, short plain words), plus the pieces (tokens) and their sample values.
   Classic script, loaded before folders.js. Nothing here touches the page. */
const FO_T = {
  title: 'Project folders',
  intro: 'These are the folders every backup drive gets for this project. Each card then goes into its own day and roll folders.',
  note: 'Saving changes nothing on your drives. The next offload creates any new folders. Files already offloaded stay where they are. Nothing is ever created on a camera card.',
  roMac: 'This Mac is read-only. Change the structure on the main Mac.',
  empty: 'Open or create a project to build its folders.',
  legacyHead: 'This project still uses its original folder layout.',
  legacyEx: 'Example: ',
  legacyNothing: 'Nothing changes until you save.',
  legacyFrom: (n) => 'Start with day ' + n + ' (the next day).',
  saved: 'Saved. The next offload uses this structure.',
  undone: 'Undone. The previous structure is back.',
  unsaved: 'You have unsaved folder changes.',
  conflict: 'The structure was changed elsewhere.',
  fullAsk: (n) => 'Add the AI and export folders from the full 2T5 structure? This adds ' + n + ' folders to this project. They are created on the drives with the next offload.',
  fullNone: 'This project already has every folder of the full 2T5 structure.',
  saveNote: 'Renamed, moved and removed folders stay on the drives with their files. New offloads use the new names.',
  populated: (n) => n + (n === 1 ? ' offload is' : ' offloads are') + ' in this folder. Its files stay there.',
  merge: 'This name matches a folder that already exists. New offloads will go into it.',
  pvFixed: (n) => 'Created with the first offload (' + n + ' folders)',
  pvWhere: 'Where this card goes',
  pvNext: 'Next day, other camera',
  pvBelow: "The card's own folders go below this.",
  noSerial: 'No serial could be read from this card or its reader.',
  badges: { footage: 'Footage', sound: 'Sound', stills: 'Photos', card: 'Changes per card', lazy: 'Created with the first card' },
  roles: [['', 'None'], ['footage', 'Footage'], ['sound', 'Sound'], ['stills', 'Photos']],
  fail: {
    head: (lbl, why) => lbl + ' could not create its folders' + (why ? ': ' + why : '') + '.',
    going: (w) => w + ' is copying now.',
    safe: 'The card is not safe to format until both copies are verified.',
    choose: 'Choose what happens next.',
    nothing: 'Not started. No backup drive could create its folders. Nothing was copied.',
    waiting: (lbl) => 'Waiting for ' + lbl + '. Nothing is copied until it can create its folders.'
  }
};
/* pieces (spec section 5). ex = the sample value the preview uses; "more" pieces print no-<piece> on most cards */
const FO_TOKENS = {
  main: [
    ['day_dir', 'Day folder', 'D01-10-15OCT'], ['roll_dir', 'Roll folder', 'D01-RV-BMD6K-R01'], ['date', 'Date', '2026-10-15'], ['cam_slug', 'Camera slug', 'BMD6K'],
    ['card', 'Card', 'R001'], ['kind', 'Kind', 'RV'], ['operator', 'Operator', 'Ayse'], ['project', 'Project', '2026-10-MERZIGO']
  ],
  parts: [['day_nn', 'Day number', '01'], ['month_nn', 'Month number', '10'], ['dom', 'Day of month', '15'], ['mon', 'Month name', 'OCT'], ['roll_no', 'Roll number', '01'], ['clip_type', 'Clip type', 'VIDEO']],
  more: [['scene', 'Scene', 'no-scene'], ['shot', 'Shot', 'no-shot'], ['take', 'Take', 'no-take'], ['reel', 'Reel', 'no-reel'], ['codec', 'Codec', 'BRAW'],
    ['day', 'Day', 'D01'], ['camera', 'Camera', 'Cam A'], ['roll', 'Roll', 'R01'], ['bin', 'Bin', 'R001'], ['volume', 'Volume', 'EOS_DIGITAL'], ['source_folder', 'Source folder', 'CLIP']]
};

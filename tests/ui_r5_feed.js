(() => {
  const ser = (b, a) => Array.from({length: 60}, (_, i) => Math.max(0, b + a * Math.sin(i / 5) + (i % 7)));
  const ph = (key, state, frac, mbs, eta, el) => ({key, state, frac, mbs, eta, elapsed: el, items: null});
  const job = {job_id: 7, phase: 'copy', card: 'Cam A · A001 · roll A001', paused: false, overall: 0.43, elapsed: 312, eta: 410, mbs_now: 438.2, mbs_avg: 401.7,
    bytes: {done: 118e9, total: 275e9}, files: {done: 41, total: 96}, file: {name: 'CLIPS/A001_C042.mov', idx: 42, of: 96, size: 4.2e9, done: 1.9e9},
    data: {gb_per_min: 24.1, gb_per_min_now: 26.3, clip_bitrate_mbps: 880},
    bottleneck: {text: 'reader 438 MB/s, limited by Copy B 212 MB/s', limiter: 'Copy B', mbs: 212},
    phases: [ph('copy','active',0.43,438,410,312), ph('verify','active',0.21,520,300,120), ph('mhl','pending',0,null,null,0), ph('metadata','pending',0,null,null,0), ph('thumbs','pending',0,null,null,0), ph('reports','skipped',1,null,null,0)],
    dests: [{role:'A',name:'DRV-A SSD',written:118e9,of:275e9,write_dev_mbs:436,verify_mbs:512,verify_files:22,free_after:1.4e12,frac:.4},{role:'B',name:'DRV-B HDD',written:96e9,of:275e9,write_dev_mbs:212,verify_mbs:190,verify_files:14,free_after:61e9,frac:.3}],
    disks: [{label:'Card SONY_A001',dir:'read',bus:'USB 3.2',fs:'exFAT',now:438,avg:401,peak:512,series:ser(420,60),history_avg:395,history_runs:12,slow:false},
            {label:'Copy A DRV-A SSD',dir:'write',bus:'Thunderbolt',fs:'APFS',now:436,avg:399,peak:510,series:ser(400,70),history_avg:410,history_runs:18,slow:false},
            {label:'Copy B DRV-B HDD',dir:'write',bus:'USB 3.0',fs:'HFS+',now:212,avg:208,peak:231,series:ser(200,25),history_avg:260,history_runs:9,slow:true},
            {label:'Copy A read-back',dir:'read',bus:'Thunderbolt',fs:'APFS',now:512,avg:480,peak:530,series:ser(480,40),history_avg:null,history_runs:0,slow:false}]};
  const fin = JSON.parse(JSON.stringify(job)); fin.job_id = 6; fin.card = 'Cam B · B002'; fin.overall = 1; fin.state = 'mhl_error'; fin.phase = 'done'; fin.eta = null; fin.bottleneck = null;
  fin.verdict = {kind: 'attention', text: 'MHL error: both copies are verified byte for byte, but the ASC MHL for copy B is missing or failed its check.'}; fin.phases.forEach(p => { p.state = 'done'; p.frac = 1; });
  window.__live.feed({t: Date.now() / 1000, jobs: [job], finished: [fin], queue: [{id: 8, card_label: 'Cam A · A002', state: 'queued', reason: null, total_bytes: 120e9}], needs: [], peer: null});
})();

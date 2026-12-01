// Loaded first. Reports page problems to the widget's log file (bridge.log) through the
// native IPC channel, so errors are visible even when the renderer never connects.
(function () {
  function send(m) {
    try { if (window.ipc) window.ipc.postMessage(JSON.stringify({ t: 'log', msg: String(m).slice(0, 2000) })); } catch (e) { /* not in the widget */ }
  }
  window.addEventListener('error', function (e) {
    var t = e.target;
    if (t && t.tagName === 'SCRIPT') send('script failed to load: ' + t.src);
    else send('page error: ' + e.message + ' at ' + e.filename + ':' + e.lineno + ':' + e.colno);
  }, true);
  window.addEventListener('unhandledrejection', function (e) {
    send('unhandled promise error: ' + (e.reason && (e.reason.stack || e.reason)));
  });
  send('page loaded');
  window.__bridgeBoot = send;
})();

// Full screen for a whole part (Designer, Query, Analytics): a small button at the bottom right. It hides the navigation
// bar, asks the browser for the whole screen when it may, and shows "Press Esc to exit" for a few seconds. Esc (or the
// button again) comes back. Dialogs that are open get the Esc first (they close; a second Esc leaves full screen).
import { useCallback, useEffect, useState } from 'react';
import './full-screen.css';

const DIALOG = '[role="dialog"], [aria-modal="true"], .aw-back, .modal-back, .pop-back, .tg-back';

export default function FullScreen({ label = 'Full screen' }) {
  const [on, setOn] = useState(false);
  const [hint, setHint] = useState(false);
  const leave = useCallback(() => {
    setOn(false);
    if (document.fullscreenElement) document.exitFullscreen?.().catch(() => {});
  }, []);
  const enter = () => {
    setOn(true);
    setHint(true);
    const root = document.documentElement;
    if (root.requestFullscreen && document.fullscreenEnabled !== false && !document.fullscreenElement) root.requestFullscreen({ navigationUI: 'hide' }).catch(() => {});
  };
  useEffect(() => {
    document.documentElement.classList.toggle('fx-full', on);
    window.dispatchEvent(new Event('resize'));                  // charts and the canvas measure again
    return () => document.documentElement.classList.remove('fx-full');
  }, [on]);
  useEffect(() => {
    if (!hint) return undefined;
    const timer = setTimeout(() => setHint(false), 3500);
    return () => clearTimeout(timer);
  }, [hint]);
  useEffect(() => {
    if (!on) return undefined;
    const key = (event) => {
      if (event.key !== 'Escape' || event.defaultPrevented || document.querySelector(DIALOG)) return;
      leave();
    };
    const changed = () => { if (!document.fullscreenElement) setOn(false); };   // the browser's own Esc
    window.addEventListener('keydown', key);
    document.addEventListener('fullscreenchange', changed);
    return () => { window.removeEventListener('keydown', key); document.removeEventListener('fullscreenchange', changed); };
  }, [on, leave]);
  return (
    <>
      <button type="button" className={`fx-full-btn${on ? ' on' : ''}`} onClick={on ? leave : enter} aria-pressed={on}
        title={on ? 'Leave full screen (Esc)' : `${label}: hide the bar and use the whole screen`} aria-label={on ? 'Leave full screen' : label}>
        <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d={on ? 'M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5' : 'M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5'} />
        </svg>
        <span>{on ? 'Exit' : 'Full screen'}</span>
      </button>
      {on && hint && <div className="fx-full-hint" role="status">Press <kbd>Esc</kbd> to exit full screen</div>}
    </>
  );
}

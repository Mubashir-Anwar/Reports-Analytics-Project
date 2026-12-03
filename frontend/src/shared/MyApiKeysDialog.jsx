// "My API keys" from the account menu: the signed-in user's own keys, in a dialog over any page.
import { useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import ApiKeysPanel from './ApiKeysPanel.jsx';

export default function MyApiKeysDialog({ me, onClose }) {
  const box = useRef(null);
  useEffect(() => {
    const before = document.activeElement;
    box.current?.focus();
    const escape = (event) => { if (event.key === 'Escape') onClose(); };
    document.addEventListener('keydown', escape);
    return () => { document.removeEventListener('keydown', escape); before?.focus?.(); };
  }, [onClose]);
  return createPortal(
    <div className="akp-back" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <div className="akp-dialog" role="dialog" aria-modal="true" aria-label="My API keys" tabIndex={-1} ref={box}>
        <button type="button" className="akp-close" aria-label="Close" onClick={onClose}>✕</button>
        <ApiKeysPanel mine me={me} />
      </div>
    </div>
  , document.body);
}

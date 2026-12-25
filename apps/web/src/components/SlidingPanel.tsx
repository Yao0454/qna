import { useLayoutEffect, useRef, useState, type ReactElement } from 'react';

/** Keep the last panel mounted while its CSS transitions finish. */
export function SlidingPanel({ children }: { children: ReactElement | null }) {
  const last = useRef(children);
  const initialPanel = useRef(Boolean(children));
  const wrapper = useRef<HTMLDivElement>(null);
  const [closingDone, setClosingDone] = useState(false);
  useLayoutEffect(() => {
    if (children) {
      last.current = children;
      setClosingDone(false);
      return;
    }
    initialPanel.current = false;
    let cancelled = false;
    const panel = wrapper.current?.querySelector('aside');
    // Flush the closing styles before WebKit enumerates the transitions.
    panel?.getBoundingClientRect();
    const transitions = panel?.getAnimations() ?? [];
    const finish = () => {
      if (!cancelled) {
        last.current = null;
        setClosingDone(true);
      }
    };
    if (transitions.length) void Promise.allSettled(transitions.map(t => t.finished)).then(finish);
    else finish();
    return () => { cancelled = true; };
  }, [children]);
  if (!children && (closingDone || !last.current)) return null;
  return <div ref={wrapper} className="sliding-panel" data-initial={initialPanel.current} data-closed={!children} inert={!children}>
    {children ?? last.current}
  </div>;
}

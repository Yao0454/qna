import { useEffect, useState } from 'react';
import { Moon, Sun } from 'lucide-react';

export default function ThemeIcon({ sun }: { sun: boolean }) {
  const [current, setCurrent] = useState(sun);
  const [previous, setPrevious] = useState<boolean | null>(null);
  if (current !== sun) {
    setPrevious(current);
    setCurrent(sun);
  }
  useEffect(() => {
    if (previous === null) return;
    const timer = window.setTimeout(() => setPrevious(null), 900);
    return () => window.clearTimeout(timer);
  }, [previous]);
  const stateClass = previous !== null ? 'theme-icon theme-icon-in' : 'theme-icon';
  return <>
    {previous !== null && <span key="prev" className="theme-icon theme-icon-out" aria-hidden="true">
      {previous ? <Sun size={17} /> : <Moon size={17} />}
    </span>}
    <span key={current ? 'sun' : 'moon'} className={stateClass} aria-hidden="true">
      {current ? <Sun size={17} /> : <Moon size={17} />}
    </span>
  </>;
}

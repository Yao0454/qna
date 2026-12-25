import { Fragment, useEffect, useState } from 'react';
import type { ThemedTokenWithVariants } from 'shiki/types';

interface Highlighted {
  code: string;
  lang: string;
  lines: ThemedTokenWithVariants[][];
}

export default function ReportCode({ code, lang, streaming }: { code: string; lang: string; streaming: boolean }) {
  const [result, setResult] = useState<Highlighted | null>(null);
  useEffect(() => {
    if (streaming) return;
    let active = true;
    import('./highlight').then(({ highlight }) => highlight(code, lang)).then(lines => {
      if (active && lines) setResult({ code, lang, lines });
    }).catch(() => { /* The original code remains readable if a grammar cannot load. */ });
    return () => { active = false; };
  }, [code, lang, streaming]);

  if (result?.code !== code || result.lang !== lang) return <code>{code}</code>;
  return <code>{result.lines.map((line, index) => <Fragment key={index}>
    {index > 0 && '\n'}{line.map((token, offset) => <span key={offset}
      style={{ color: `light-dark(${token.variants.light.color}, ${token.variants.dark.color})` }}>{token.content}</span>)}
  </Fragment>)}</code>;
}

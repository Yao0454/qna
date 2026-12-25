import { createHighlighterCore } from 'shiki/core';
import { createJavaScriptRegexEngine } from 'shiki/engine/javascript';

const grammars = {
  python: () => import('shiki/langs/python.mjs'),
  rust: () => import('shiki/langs/rust.mjs'),
  shellscript: () => import('shiki/langs/shellscript.mjs'),
  sql: () => import('shiki/langs/sql.mjs'),
  json: () => import('shiki/langs/json.mjs'),
  yaml: () => import('shiki/langs/yaml.mjs'),
  javascript: () => import('shiki/langs/javascript.mjs'),
  typescript: () => import('shiki/langs/typescript.mjs'),
};
type Language = keyof typeof grammars;
const aliases: Record<string, Language | undefined> = {
  py: 'python', rs: 'rust', sh: 'shellscript', bash: 'shellscript', shell: 'shellscript',
  yml: 'yaml', js: 'javascript', ts: 'typescript',
};

const highlighter = createHighlighterCore({
  engine: createJavaScriptRegexEngine({ forgiving: true }),
  langs: [],
  themes: [import('shiki/themes/github-light.mjs'), import('shiki/themes/github-dark.mjs')],
});

export async function highlight(code: string, name: string) {
  const lang = aliases[name] ?? name;
  if (!Object.hasOwn(grammars, lang)) return null;
  const instance = await highlighter;
  if (!instance.getLoadedLanguages().includes(lang)) {
    await instance.loadLanguage(grammars[lang as Language]());
  }
  return instance.codeToTokensWithThemes(code, {
    lang, themes: { light: 'github-light', dark: 'github-dark' },
  });
}

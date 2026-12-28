/** Minimal dependency-free syntax highlighter for the transcript code blocks. */

export type TokenClass = 'kw' | 'lit' | 'str' | 'num' | 'com' | 'fn' | 'prop';

export interface Token {
  text: string;
  cls?: TokenClass;
}

interface Spec {
  line?: string[];
  block?: [string, string];
  quotes?: string[];
  triple?: string[];
  keywords: string[];
  literals?: string[];
  /** Treat tokens right before `:` as keys (json/yaml/css). */
  keys?: boolean;
  caseInsensitive?: boolean;
}

const js: Spec = {
  line: ['//'],
  block: ['/*', '*/'],
  quotes: ['"', "'", '`'],
  keywords: [
    'abstract',
    'as',
    'async',
    'await',
    'break',
    'case',
    'catch',
    'class',
    'const',
    'continue',
    'declare',
    'default',
    'delete',
    'do',
    'else',
    'enum',
    'export',
    'extends',
    'finally',
    'for',
    'from',
    'function',
    'if',
    'implements',
    'import',
    'in',
    'instanceof',
    'interface',
    'keyof',
    'let',
    'namespace',
    'new',
    'of',
    'private',
    'protected',
    'public',
    'readonly',
    'return',
    'satisfies',
    'static',
    'super',
    'switch',
    'this',
    'throw',
    'try',
    'type',
    'typeof',
    'var',
    'void',
    'while',
    'yield',
  ],
  literals: ['true', 'false', 'null', 'undefined', 'NaN', 'Infinity'],
};

const python: Spec = {
  line: ['#'],
  quotes: ['"', "'"],
  triple: ['"""', "'''"],
  keywords: [
    'and',
    'as',
    'assert',
    'async',
    'await',
    'break',
    'class',
    'continue',
    'def',
    'del',
    'elif',
    'else',
    'except',
    'finally',
    'for',
    'from',
    'global',
    'if',
    'import',
    'in',
    'is',
    'lambda',
    'match',
    'nonlocal',
    'not',
    'or',
    'pass',
    'raise',
    'return',
    'try',
    'while',
    'with',
    'yield',
  ],
  literals: ['True', 'False', 'None', 'self'],
};

const shell: Spec = {
  line: ['#'],
  quotes: ['"', "'"],
  keywords: [
    'case',
    'do',
    'done',
    'elif',
    'else',
    'esac',
    'exit',
    'export',
    'fi',
    'for',
    'function',
    'if',
    'in',
    'local',
    'read',
    'return',
    'set',
    'source',
    'then',
    'until',
    'while',
  ],
  literals: ['true', 'false'],
};

const sql: Spec = {
  line: ['--'],
  block: ['/*', '*/'],
  quotes: ["'", '"'],
  caseInsensitive: true,
  keywords: [
    'add',
    'all',
    'alter',
    'and',
    'as',
    'asc',
    'begin',
    'between',
    'by',
    'case',
    'cast',
    'commit',
    'create',
    'delete',
    'desc',
    'distinct',
    'drop',
    'else',
    'end',
    'exists',
    'from',
    'full',
    'group',
    'having',
    'in',
    'index',
    'inner',
    'insert',
    'into',
    'join',
    'left',
    'like',
    'limit',
    'not',
    'null',
    'offset',
    'on',
    'or',
    'order',
    'outer',
    'primary',
    'references',
    'right',
    'rollback',
    'select',
    'set',
    'table',
    'then',
    'union',
    'unique',
    'update',
    'values',
    'view',
    'when',
    'where',
    'with',
  ],
  literals: ['true', 'false', 'current_timestamp'],
};

const json: Spec = {
  quotes: ['"'],
  keys: true,
  keywords: [],
  literals: ['true', 'false', 'null'],
};

const yaml: Spec = {
  line: ['#'],
  quotes: ['"', "'"],
  keys: true,
  keywords: [],
  literals: ['true', 'false', 'null', 'yes', 'no', 'on', 'off'],
};

const css: Spec = {
  block: ['/*', '*/'],
  quotes: ['"', "'"],
  keys: true,
  keywords: ['important', 'media', 'import', 'keyframes', 'from', 'to', 'root'],
  literals: ['inherit', 'initial', 'unset', 'auto', 'none'],
};

const go: Spec = {
  line: ['//'],
  block: ['/*', '*/'],
  quotes: ['"', '`'],
  keywords: [
    'break',
    'case',
    'chan',
    'const',
    'continue',
    'default',
    'defer',
    'else',
    'fallthrough',
    'for',
    'func',
    'go',
    'goto',
    'if',
    'import',
    'interface',
    'map',
    'package',
    'range',
    'return',
    'select',
    'struct',
    'switch',
    'type',
    'var',
  ],
  literals: ['true', 'false', 'nil', 'iota'],
};

const rust: Spec = {
  line: ['//'],
  block: ['/*', '*/'],
  quotes: ['"'],
  keywords: [
    'as',
    'async',
    'await',
    'break',
    'const',
    'continue',
    'crate',
    'dyn',
    'else',
    'enum',
    'extern',
    'fn',
    'for',
    'if',
    'impl',
    'in',
    'let',
    'loop',
    'match',
    'mod',
    'move',
    'mut',
    'pub',
    'ref',
    'return',
    'self',
    'static',
    'struct',
    'super',
    'trait',
    'type',
    'unsafe',
    'use',
    'where',
    'while',
  ],
  literals: ['true', 'false', 'None', 'Some', 'Ok', 'Err'],
};

const specs: Record<string, Spec> = {
  js,
  jsx: js,
  mjs: js,
  cjs: js,
  javascript: js,
  ts: js,
  tsx: js,
  typescript: js,
  python,
  py: python,
  bash: shell,
  sh: shell,
  shell,
  zsh: shell,
  console: shell,
  sql,
  sqlite: sql,
  postgres: sql,
  mysql: sql,
  json,
  jsonc: json,
  yaml,
  yml: yaml,
  css,
  scss: css,
  less: css,
  go,
  golang: go,
  rust,
  rs: rust,
};

const numberPattern = /^(?:0[xX][0-9a-fA-F]+|0[bB][01]+|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)/;
const wordPattern = /^[\w$][\w$-]*/;

export function highlight(code: string, language: string | undefined): Token[] {
  const spec = specs[(language ?? '').toLowerCase()];
  if (!spec || !code) return code ? [{ text: code }] : [];

  const tokens: Token[] = [];
  const keywords = new Set(spec.keywords.map((word) => normalize(word, spec)));
  const literals = new Set((spec.literals ?? []).map((word) => normalize(word, spec)));

  const push = (text: string, cls?: TokenClass) => {
    if (!text) return;
    const last = tokens[tokens.length - 1];
    if (last && last.cls === cls) last.text += text;
    else tokens.push({ text, cls });
  };
  const rest = (index: number) => code.slice(index);
  const nextMeaningful = (index: number) => {
    let cursor = index;
    while (cursor < code.length && /\s/.test(code[cursor])) cursor += 1;
    return code[cursor];
  };

  let i = 0;
  while (i < code.length) {
    const char = code[i];

    if (spec.block && rest(i).startsWith(spec.block[0])) {
      const end = code.indexOf(spec.block[1], i + spec.block[0].length);
      const stop = end === -1 ? code.length : end + spec.block[1].length;
      push(code.slice(i, stop), 'com');
      i = stop;
      continue;
    }

    const line = spec.line?.find((prefix) => rest(i).startsWith(prefix));
    if (line) {
      const end = code.indexOf('\n', i);
      const stop = end === -1 ? code.length : end;
      push(code.slice(i, stop), 'com');
      i = stop;
      continue;
    }

    const triple = spec.triple?.find((quoter) => rest(i).startsWith(quoter));
    if (triple) {
      const end = code.indexOf(triple, i + triple.length);
      const stop = end === -1 ? code.length : end + triple.length;
      push(code.slice(i, stop), 'str');
      i = stop;
      continue;
    }

    if (spec.quotes?.includes(char)) {
      let cursor = i + 1;
      while (cursor < code.length) {
        if (code[cursor] === '\\') {
          cursor += 2;
          continue;
        }
        if (code[cursor] === char) {
          cursor += 1;
          break;
        }
        if (code[cursor] === '\n' && char !== '`') break;
        cursor += 1;
      }
      const text = code.slice(i, cursor);
      push(text, spec.keys && nextMeaningful(cursor) === ':' ? 'prop' : 'str');
      i = cursor;
      continue;
    }

    const digits = /\d/.test(char) ? numberPattern.exec(rest(i)) : null;
    if (digits) {
      push(digits[0], 'num');
      i += digits[0].length;
      continue;
    }

    if (/[A-Za-z_$]/.test(char)) {
      const match = wordPattern.exec(rest(i));
      const text = match ? match[0] : char;
      const key = normalize(text, spec);
      if (keywords.has(key)) push(text, 'kw');
      else if (literals.has(key)) push(text, 'lit');
      else if (nextMeaningful(i + text.length) === '(') push(text, 'fn');
      else if (spec.keys && nextMeaningful(i + text.length) === ':') push(text, 'prop');
      else push(text);
      i += text.length;
      continue;
    }

    push(char);
    i += 1;
  }
  return tokens;
}

function normalize(word: string, spec: Spec) {
  return spec.caseInsensitive ? word.toLowerCase() : word;
}

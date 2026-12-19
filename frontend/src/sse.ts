export interface Frame {
  name: string;
  data: string;
}

export async function* readEvents(body: ReadableStream<Uint8Array>): AsyncGenerator<Frame> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let name = 'message';
  let fields: string[] = [];
  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      while (buffer.length) {
        const end = buffer.search(/[\r\n]/);
        if (end === -1 || (!done && buffer[end] === '\r' && end === buffer.length - 1)) break;
        const line = buffer.slice(0, end);
        const length = buffer.slice(end, end + 2) === '\r\n' ? 2 : 1;
        buffer = buffer.slice(end + length);
        if (!line) {
          if (fields.length) yield { name, data: fields.join('\n') };
          name = 'message';
          fields = [];
          continue;
        }
        const colon = line.indexOf(':');
        const key = colon === -1 ? line : line.slice(0, colon);
        const value = colon === -1 ? '' : line.slice(colon + 1).replace(/^ /, '');
        if (key === 'event') name = value || 'message';
        if (key === 'data') fields.push(value);
      }
      if (done) return;
    }
  } finally {
    try {
      await reader.cancel();
    } finally {
      reader.releaseLock();
    }
  }
}

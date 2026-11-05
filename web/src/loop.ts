// Loop under construction in the UI: nodes -> parallel branches -> pad ids.
// Text form is identical to the CLI/`LoopDefinition` syntax ("C1.1|C2.1 Q1.D ...").

export type LoopNodes = string[][][]

export function loopToText(nodes: LoopNodes): string {
  return nodes.map((n) => n.map((br) => br.join('+')).join('|')).join(' ')
}

export function loopFromText(text: string): LoopNodes {
  return text
    .split(/\s+/)
    .filter(Boolean)
    .map((tok) =>
      tok
        .split('|')
        .filter(Boolean)
        .map((br) => br.split('+').filter(Boolean)),
    )
}

/** Apply a pad click. plain: new node; shift: add to current terminal (pad group);
 *  alt/ctrl: new parallel branch in the current node. */
export function addPad(nodes: LoopNodes, padId: string, mode: 'node' | 'group' | 'branch'): LoopNodes {
  const out = nodes.map((n) => n.map((b) => [...b]))
  const last = out[out.length - 1]
  if (mode === 'node' || !last) {
    out.push([[padId]])
  } else if (mode === 'group') {
    const br = last[last.length - 1]
    if (!br.includes(padId)) br.push(padId)
  } else {
    last.push([padId])
  }
  return out
}

import type { WorkflowNode } from '@/services/api'

/** Group nodes into dependency levels so the plan reads top to bottom as it runs. */
export function levels(nodes: WorkflowNode[]): WorkflowNode[][] {
  const byKey = new Map(nodes.map((n) => [n.key, n]))
  const depth = new Map<string, number>()
  const visit = (node: WorkflowNode, seen: Set<string>): number => {
    const known = depth.get(node.key)
    if (known !== undefined) return known
    if (seen.has(node.key)) return 0 // the server validates plans as acyclic; never loop here
    seen.add(node.key)
    let d = 0
    for (const dep of node.depends_on) {
      const parent = byKey.get(dep)
      if (parent) d = Math.max(d, visit(parent, seen) + 1)
    }
    depth.set(node.key, d)
    return d
  }
  for (const node of nodes) visit(node, new Set())
  const out: WorkflowNode[][] = []
  for (const node of nodes) {
    const d = depth.get(node.key) ?? 0
    ;(out[d] ??= []).push(node)
  }
  return out.filter(Boolean)
}

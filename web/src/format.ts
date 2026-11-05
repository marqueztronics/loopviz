export function fmtJ(j: number): string {
  if (j < 1e-6) return '≈ 0 A/mm²' // numerical noise on layers without loop current
  if (j >= 100) return `${j.toFixed(0)} A/mm²`
  if (j >= 1) return `${j.toFixed(1)} A/mm²`
  return `${j.toPrecision(2)} A/mm²`
}

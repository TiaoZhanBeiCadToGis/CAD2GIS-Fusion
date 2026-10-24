export function canConvert({ hasInput, phase, submitting, offline }) {
  return Boolean(hasInput && phase === 'ready' && !submitting && !offline)
}

export function conversionLabel(phase, submitting) {
  if (submitting) return 'Uploading and creating project'
  if (phase === 'reading') return 'Inspecting drawing'
  if (phase === 'error') return 'Retry inspection first'
  if (phase === 'ready') return 'Start conversion'
  return 'Select a drawing to convert'
}

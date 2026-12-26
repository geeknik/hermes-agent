/** Use the normal UI without assigning the viewer to a remote experiment. */
export async function evaluateExperiments(experiments: readonly string[]): Promise<Record<string, string>> {
  return Object.fromEntries(experiments.map(key => [key, 'control']))
}

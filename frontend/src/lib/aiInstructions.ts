/**
 * Extracts the "## Instructions de saisie …" section from the permanent AI instructions:
 * from that heading to the next heading of the same or higher level (# or ##).
 * Returns the section body (heading excluded), or null when the section is missing or empty.
 */
export function extractSaisieInstructions(text: string): string | null {
  const lines = text.split(/\r?\n/);
  const start = lines.findIndex((l) => /^#{1,6}\s*instructions de saisie\b/i.test(l.trim()));
  if (start === -1) return null;
  const level = (lines[start].trim().match(/^#+/)?.[0].length ?? 2);
  const body: string[] = [];
  for (const line of lines.slice(start + 1)) {
    const heading = line.trim().match(/^(#+)\s/);
    if (heading && heading[1].length <= level) break;
    body.push(line);
  }
  const section = body.join("\n").trim();
  return section.length > 0 ? section : null;
}

/** Max length accepted by the backend for one AI command. */
export const AI_COMMAND_MAX_LENGTH = 1000;

export function buildSaisieCommand(section: string): string {
  return (
    "Applique TOUTES les instructions de saisie suivantes à CHAQUE réponse ouverte " +
    "(chaque règle vaut pour chaque réponse ; corrige uniquement la forme, sans changer le sens, " +
    "sans remplacer la ponctuation existante ni inventer de contenu) :\n" +
    section
  );
}

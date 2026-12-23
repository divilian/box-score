---
name: populate
description: >-
  Research and populate a named Box Score fighter's profile, portrait,
  professional bouts, and the opponent birth dates needed to display
  ages at each bout.
---

# Completely populate a Box Score fighter

Keep this light enough for a reasonably affordable server. Use one session and no subagents. Run one shell or database command at a time and wait for it to finish.

1. **Start with local MongoDB.** Find the fighter and their existing bouts, then use the web to research missing facts and reconcile the full professional record.
2. **Fill the profile and bouts.** Add sourced stats, a credited portrait, and as much bout detail as the evidence supports, including scheduled rounds and weigh-ins.
3. **Fill both fighters’ ages.** Research missing birth dates for the featured fighter and every opponent, including opponents already in MongoDB. Store a sourced full `birth_date` when available, or the best supported `birth_year` when sources give only a year or a reported age. Cite the evidence for each estimate and flag disputed dates with `birth_date_disputed`. Box Score calculates the age at every bout from the boxer record. Leave the age unknown only if the research yields no usable estimate.
4. **Check pre-fight odds and YouTube footage for every bout.** Include bouts already stored in MongoDB. Reuse existing entries when the evidence supports them. For each missing or unsupported entry, run both checks independently.
   - **Pre-fight odds.** Search both fighters’ names, the bout date, and terms such as `odds`, `favorite`, and `betting line`. Try alternate spellings, ring names, or the venue as needed. Check contemporary newspaper or wire coverage near the bout date and historical fight references, using alternate outlets or archives if a source is inaccessible. Cite the line in `sources` and store it as `betting_odds` using the existing schema. Record any qualification the source gives, such as opening odds. Report conflicting lines or unresolved favorite identity without guessing or overwriting a stored fact.
   - **YouTube footage.** Search YouTube and the web using both names and the bout date or year. Check alternate names, rematch numbers, and longer event broadcasts, compilations, or highlight reels when relevant. Open candidate uploads and confirm the footage shows the correct bout. Prefer the shortest verified full fight. If only verified excerpts or highlights are available, link those. Use `start_seconds` when the bout starts within a longer upload and the offset is verifiable. Recheck existing links for availability and bout identity.
   - **Account for every blank.** Leave a field blank only after a completed search yields no usable odds or no verified YouTube footage. Report the bout, the missing field, and the sources or searches checked. Distinguish a completed search from one blocked by access, conflicting evidence, or incomplete verification. Resolve outstanding checks before declaring population complete. A completed search can establish that no evidence was found in the sources checked.
5. **Verify the rendered page.** Check the bout count, career tally, both age cells, Odds, and Video in every bout against local MongoDB. Confirm the rendered odds reflect the featured fighter’s perspective and that each YouTube link and playback offset match the verified upload. Report any fighters whose ages still show a dash after research, any remaining odds or video blanks, and any disputed facts. Rerunning the skill should pick up where it left off.

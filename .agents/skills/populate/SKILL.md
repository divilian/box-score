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
2. **Fill the profile and bouts.** Add sourced stats, a credited portrait, and as much bout detail as the evidence supports, including scheduled rounds, weigh-ins, odds, and verified recordings.
3. **Fill both fighters’ ages.** Research missing birth dates for the featured fighter and every opponent, including opponents already in MongoDB. Store a sourced full `birth_date` when available, or the best supported `birth_year` when sources give only a year or a reported age. Cite the evidence for each estimate and flag disputed dates with `birth_date_disputed`. Box Score calculates the age at every bout from the boxer record. Leave the age unknown only if the research yields no usable estimate.
4. **Verify the rendered page.** Check the bout count, career tally, and both age cells in every bout against local MongoDB. Report any fighters whose ages still show a dash after research, along with any disputed facts. Rerunning the skill should pick up where it left off.

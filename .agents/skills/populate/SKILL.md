---
name: populate
description: >-
  Research and populate a named Box Score fighter's profile, portrait,
  professional bouts, and the opponent birth dates needed to display
  ages at each bout.
---

# Completely populate a Box Score fighter

1. **Start with local MongoDB.** Find the fighter and their existing bouts, then use the web to research missing facts and reconcile the full professional record.
2. **Fill the profile and bouts.** Add sourced stats, a credited portrait, and as much bout detail as the evidence supports, including scheduled rounds, weigh-ins, odds, and verified recordings.
3. **Fill both fighters’ ages.** Research missing birth dates for opponents and store them on their boxer records. Box Score already calculates age on the bout date from `birth_date`, so an opponent’s age can appear even when the rest of their profile is sparse. One sourced birth date fills every applicable bout row across the site.
4. **Verify the rendered page.** Check the bout count, career tally, and both age columns against local MongoDB. Report any remaining gaps or disputed facts. Rerunning the skill should pick up where it left off.

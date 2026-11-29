# Implementation Plan - Flat iOS Grouped Style for Main Screen and Express Cards

## Goal
Redesign the main screen (`TodayPage` and `ExpressCard`) to eliminate all outer card borders, boxed event cards, and heavy grey containers, transforming the interface into a completely flat, clean iOS-style grouped list with hairline dividers.

## Proposed Changes

### 1. `src/components/ui/ExpressCard.tsx`
- Remove outer border, heavy background container, and card shadows (`rounded-[12px] bg-white dark:bg-[#1C1C1E] border border-[#E5E5EA] dark:border-[#2C2C2E]`).
- Convert the express block into a clean flat section where the header, metadata, and event list flow naturally with thin hairline dividers (`divide-y divide-[#E5E5EA] dark:divide-[#2C2C2E]`).
- Ensure each event inside the express is a flat row with zero background boxes, highlighting team names, prediction outcome, odds, and status clearly.
- Lighten secondary metadata (tournament, date/time) so the primary focus remains on teams, odds, and prediction.

### 2. `src/components/TodayPage.tsx`
- Clean up container styling around the date switcher and express sections to ensure flat, airy layout with generous iOS spacing (`16px`).
- Remove any redundant card wrappers, making the express items read as seamless native iOS list groups.

## Verification Plan
- Run `npx --yes tsx --test src/utils/analyticsLogic.test.ts` to verify pure logic.
- Run `compile_applet` and `lint_applet`.
- Restart dev server and capture screenshot in headless Chromium (`playwright-cli`) at 390x844 to visually verify that outer card borders are completely removed and the flat iOS list style looks pristine in Light and Dark themes.

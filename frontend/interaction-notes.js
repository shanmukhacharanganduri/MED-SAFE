// Hand-written notes keyed by the two lowercase drug names in alphabetical order.
// A note is shown only when the checker finds a label mention for that pair.
export const INTERACTION_NOTES = {
    "ibuprofen+warfarin": {
        headline: "Higher risk of bleeding",
        action: "Ask your doctor or pharmacist before taking ibuprofen with warfarin.",
        effect: "Taking them together raises the chance of bleeding in the stomach or intestines.",
        warningSigns: "Call your healthcare provider right away if you vomit blood or have bloody or black, tarry stools.",
        sourceLabel: "Ibuprofen FDA label and Medication Guide (DailyMed)",
        sourceUrl: "https://www.dailymed.nlm.nih.gov/dailymed/fda/fdaDrugXsl.cfm?setid=138edf0b-d7da-44b6-b010-d311a37087fe&type=display"
    }
};

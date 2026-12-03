export const HERO_LOOP_DURATION_S = 54.0;

export const HERO_EXCHANGES = [
  {
    id: "closing",
    speakerA: "coat" as const,
    question: "When does this one close?",
    speakerB: "backpack" as const,
    reply: "The deadline’s on the listing.",
  },
  {
    id: "living-costs",
    speakerA: "scarf" as const,
    question: "Does it cover living costs?",
    speakerB: "sweater" as const,
    reply: "Let’s check what’s included.",
  },
  {
    id: "documents",
    speakerA: "navyHoodie" as const,
    question: "Which documents do I need?",
    speakerB: "headphones" as const,
    reply: "Have you checked the requirements?",
  },
  {
    id: "cgpa",
    speakerA: "yellowScarf" as const,
    question: "What CGPA do I need?",
    speakerB: "walker" as const,
    reply: "Minimum 3.5 for this award.",
  },
  {
    id: "abroad",
    speakerA: "jacket" as const,
    question: "Is tuition fully covered?",
    speakerB: "whitePack" as const,
    reply: "Yes, plus a monthly stipend.",
  },
] as const;

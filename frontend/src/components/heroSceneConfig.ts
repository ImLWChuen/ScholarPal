export const HERO_LOOP_DURATION_S = 24.0;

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
    speakerB: "walker" as const,
    reply: "Let’s check what’s included.",
  },
  {
    id: "documents",
    speakerA: "backpack" as const,
    question: "Which documents do I need?",
    speakerB: "scarf" as const,
    reply: "Have you checked the requirements?",
  },
] as const;

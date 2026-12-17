import "../welcome.css";

export interface Topic {
  title: string;
  text: string;
  points?: [string, string][];
}

// The welcome screens show these one at a time, the About page shows them together.
export const topics: Topic[] = [
  {
    title: "Welcome to Averon",
    text: "AI checks every purchase request. People stay in control of the spending.",
  },
  {
    title: "This is a demo",
    text: "Try everything with sample data. Nothing is really bought, and you don’t need an account.",
    points: [
      ["A private workspace", "Your requests and budgets are yours alone for 60 minutes."],
      ["Five requests", "You can also change a quantity twice during review."],
      ["Every role", "Switch between Requester, Manager and Finance at any time."],
    ],
  },
  {
    title: "What Averon does",
    text: "Write what you want to buy in plain English. An AI agent reads it, finds the company policy that applies, and checks the supplier and the budget. A small, safe purchase is approved automatically. Anything else waits for a person.",
  },
  {
    title: "What makes it different",
    text: "Averon uses AI to read and explain, never to control the money.",
    points: [
      ["Code does the math", "Totals and approval levels come from fixed rules, not from AI."],
      ["A second AI checks the first", "If a claim can’t be confirmed, a person has to decide."],
      ["People approve", "Beyond small, safe purchases, nothing is ordered until the right reviewer says yes."],
      ["Evidence you can open", "See the checks, policy passages and timeline behind each decision."],
    ],
  },
  {
    title: "Limits of free hosting",
    text: "Averon uses real AI models on free plans, so a few things are limited here.",
    points: [
      ["About 25 purchases a day", "All visitors share this allowance."],
      ["A slow first start", "The server sleeps when idle and can take a minute or two to wake."],
      ["When the allowance runs out", "New purchases fail until it recovers. Averon never invents an answer."],
      ["What keeps working", "You can still open this session’s requests, the policies and the statistics."],
    ],
  },
];

export function Points({ points }: { points: [string, string][] }) {
  return <ul className="points">
    {points.map(([name, text]) => <li key={name}><strong>{name}</strong><span>{text}</span></li>)}
  </ul>;
}

/** The welcome information, always available. It needs no session. */
export default function AboutPage() {
  const [intro, ...rest] = topics;
  return <div className="about">
    <h1>About Averon</h1>
    <p>{intro.text}</p>
    {rest.map(topic => <section key={topic.title}>
      <h2>{topic.title}</h2>
      <div>
        <p>{topic.text}</p>
        {topic.points && <Points points={topic.points} />}
      </div>
    </section>)}
  </div>;
}

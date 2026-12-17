import { useState } from "react";
import { Icon, Mark } from "../components/Icon";
import { Points, topics } from "./AboutPage";

/** Full-screen introduction, shown once when the site is opened. */
export default function WelcomePage({ onDone }: { onDone: () => void }) {
  const [step, setStep] = useState(0);
  const { title, text, points } = topics[step];
  const last = step === topics.length - 1;

  return <main className="welcome">
    <div className="slide" aria-live="polite">
      <div key={step}>
        {step === 0 && <Mark size={76} />}
        <h1>{title}</h1>
        <p>{text}</p>
        {points && <Points points={points} />}
      </div>
    </div>
    <div className="steps">
      <button disabled={step === 0} onClick={() => setStep(step - 1)}>Previous</button>
      <span role="img" aria-label={`Step ${step + 1} of ${topics.length}`}>
        {topics.map((topic, i) => <i key={topic.title} className={i === step ? "now" : ""} />)}
      </span>
      <button className="next" onClick={() => last ? onDone() : setStep(step + 1)}>
        Next<Icon name="right" size={18} />
      </button>
    </div>
  </main>;
}

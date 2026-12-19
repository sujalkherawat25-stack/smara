import { invoke } from "@tauri-apps/api/core";
import SignInCard from "./SignInCard";
import smaraLogo from "../assets/smara-logo.svg";

const SMARA_HOME = "https://ai.syntarus.com/";

/** The first screen for someone new: sign in with the Smara account they already chat with, and everything is ready.
 *  Smara's model and memory come with the account, so there are no keys to find. Own keys are an Advanced choice. */
export default function WelcomeSignIn({ onSignedIn, onOwnKey }: { onSignedIn: () => void; onOwnKey: () => void }) {
  const open = (url: string) => { void invoke("native_open_url", { url }).catch(() => undefined); };
  return <div className="welcome-screen" role="main" aria-label="Welcome to Smara">
    <div className="welcome-box">
      <img className="welcome-mark" src={smaraLogo} alt="" aria-hidden="true" />
      <h1>Welcome to Smara</h1>
      <p className="welcome-lead">Your assistant on this PC. Sign in once with the WhatsApp or Telegram you use with Smara. Smara’s model and memory are then ready, with nothing to set up.</p>
      <SignInCard helperLabel="" locked={false} onChange={onSignedIn} />
      <ol className="welcome-steps" aria-label="How sign-in works">
        <li>Press <strong>Sign in</strong>. You get a message to send, like <strong>login ABCD-EFGH</strong> with your own code.</li>
        <li>Tap <strong>Open WhatsApp</strong> (or Telegram) and send it to Smara. It is already typed for you.</li>
        <li>Tap <strong>Yes</strong> when Smara asks. This window carries on by itself.</li>
      </ol>
      <p className="welcome-note">New to Smara? <button type="button" className="text-button" onClick={() => open(SMARA_HOME)}>Get Smara on WhatsApp</button> first. Once your account is ready, come back and sign in.</p>
      <details className="welcome-advanced"><summary>Advanced</summary>
        <p>Already pay for a model that reads 1,000,000 tokens or more? You can use your own API key instead. Memory then needs your own Syntarus key too.</p>
        <button type="button" onClick={onOwnKey}>Use my own API key</button>
      </details>
    </div>
  </div>;
}

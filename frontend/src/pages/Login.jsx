import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useAuth } from "../auth.jsx";
import Kitten from "../components/Kitten.jsx";

// Where to go after logging in: only a path on this site (never another origin).
function safeNext(next) {
  return next && next.startsWith("/") && !next.startsWith("//") ? next : "/";
}

const REFUSALS = [
  "Hmph. No friends, no username, no password.",
  "Then I'm keeping my glasses on and my paws to myself.",
  "Fine. I didn't want to see your password anyway.",
];

/**
 * The login page. The kitten asks "Are you friendly?":
 *   Yes → the log-in / sign-up form appears;
 *   No  → a playful refusal, and no form, until they change their mind.
 */
export default function Login() {
  const { user, login, signup, logout } = useAuth();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const next = safeNext(params.get("next"));

  const [step, setStep] = useState("ask"); // ask | form | no
  const [refusals, setRefusals] = useState(0);
  const [mode, setMode] = useState(params.get("mode") === "signup" ? "signup" : "login");
  const [f, setF] = useState({ username: "", password: "" });
  const [shy, setShy] = useState(false);
  const [state, setState] = useState({ busy: false, error: null });
  const firstField = useRef(null);

  useEffect(() => {
    if (step === "form") firstField.current?.focus();
  }, [step, mode]);

  const submit = async (e) => {
    e.preventDefault();
    setState({ busy: true, error: null });
    try {
      await (mode === "login" ? login : signup)(f.username.trim(), f.password);
      setState({ busy: false, error: null });
      setStep("welcome");
      setTimeout(() => navigate(next), 1100);
    } catch (err) {
      setState({ busy: false, error: err.message });
    }
  };

  const mood =
    step === "no" ? "no"
      : step === "welcome" ? "happy"
        : step === "form" ? (shy ? "shy" : state.error ? "ask" : "happy")
          : user ? "happy" : "ask";

  let bubble;
  if (user && step !== "welcome") bubble = <>Hello again, <b>{user.username}</b>!</>;
  else if (step === "ask") bubble = "Are you friendly?";
  else if (step === "no") bubble = REFUSALS[(refusals - 1) % REFUSALS.length];
  else if (step === "welcome") bubble = <>Welcome{mode === "signup" ? "" : " back"}, <b>{user?.username}</b>!</>;
  else if (shy) bubble = "I'm not looking, promise.";
  else if (state.error) bubble = "Hmm, that doesn't look right.";
  else bubble = mode === "login" ? "Yay! Tell me who you are." : "A new friend! Pick a username.";

  return (
    <section className="band login">
      <div className="login-in">
        <div className="login-cat">
          <div className="bubble" role="status" aria-live="polite" key={`${step}-${mood}-${refusals}-${mode}-${state.error ? 1 : 0}`}>
            {bubble}
          </div>
          <Kitten mood={mood} size={240} title="OptiFit's ragdoll kitten in big glasses" />
        </div>

        <div className="login-panel">
          {user && step !== "welcome" ? (
            <div className="login-card">
              <h1 className="h1-sm">You're logged in</h1>
              <p className="mute">as <b className="ink">{user.username}</b>. Your reviews are posted under this name.</p>
              <div className="login-actions">
                <Link className="btn p" to={next}>Continue</Link>
                <button className="btn s" onClick={logout}>Log out</button>
              </div>
            </div>
          ) : step === "ask" ? (
            <div className="login-card">
              <h1 className="h1-sm">Log in to OptiFit</h1>
              <p className="mute">First, a question from our receptionist.</p>
              <div className="login-actions" role="group" aria-label="Are you friendly?">
                <button className="btn p" onClick={() => setStep("form")}>Yes, I'm friendly</button>
                <button className="btn s" onClick={() => { setRefusals((n) => n + 1); setStep("no"); }}>No</button>
              </div>
            </div>
          ) : step === "no" ? (
            <div className="login-card">
              <h1 className="h1-sm">No entry</h1>
              <p className="mute">The kitten has turned away. Only friends get a username and password here.</p>
              <div className="login-actions">
                <button className="btn p" onClick={() => setStep("form")}>Okay, I'm friendly</button>
                <button className="btn s" onClick={() => setRefusals((n) => n + 1)}>Still no</button>
              </div>
            </div>
          ) : step === "welcome" ? (
            <div className="login-card">
              <h1 className="h1-sm">{mode === "signup" ? "Account created" : "Logged in"}</h1>
              <p className="mute">Taking you back…</p>
            </div>
          ) : (
            <form className="login-card login-form" onSubmit={submit}>
              <div className="tabs" role="tablist" aria-label="Account">
                <button type="button" role="tab" aria-selected={mode === "login"} className={mode === "login" ? "on" : ""}
                  onClick={() => { setMode("login"); setState({ busy: false, error: null }); }}>Log in</button>
                <button type="button" role="tab" aria-selected={mode === "signup"} className={mode === "signup" ? "on" : ""}
                  onClick={() => { setMode("signup"); setState({ busy: false, error: null }); }}>Sign up</button>
              </div>
              <label>Username
                <input ref={firstField} name="username" autoComplete="username" required minLength={3} maxLength={30}
                  pattern={mode === "signup" ? "[A-Za-z0-9][A-Za-z0-9_.\\-]{2,29}" : undefined}
                  value={f.username} onChange={(e) => setF({ ...f, username: e.target.value })} />
                {mode === "signup" && <span className="mute small">3 to 30 letters, digits, dots, dashes or underscores.</span>}
              </label>
              <label>Password
                <input name="password" type="password" required minLength={mode === "signup" ? 8 : 1} maxLength={128}
                  autoComplete={mode === "signup" ? "new-password" : "current-password"}
                  value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })}
                  onFocus={() => setShy(true)} onBlur={() => setShy(false)} />
                {mode === "signup" && <span className="mute small">At least 8 characters.</span>}
              </label>
              <button className="btn p" disabled={state.busy}>
                {state.busy ? "One moment…" : mode === "login" ? "Log in" : "Create account"}
              </button>
              {state.error && <p className="error" role="alert">{state.error}</p>}
              <p className="mute small">
                {mode === "login" ? "New here? " : "Have an account? "}
                <button type="button" className="linkish" onClick={() => { setMode(mode === "login" ? "signup" : "login"); setState({ busy: false, error: null }); }}>
                  {mode === "login" ? "Create an account" : "Log in instead"}
                </button>
              </p>
            </form>
          )}
        </div>
      </div>
    </section>
  );
}

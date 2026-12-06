import { useEffect, useRef, useState } from "react";
import { useAuth } from "../auth.jsx";

/**
 * The first screen: nothing else on the site opens until you log in. There is
 * no sign-up; accounts are added on the server (`uv run optifit-add-user`).
 */
export default function Login() {
  const { login } = useAuth();
  const [f, setF] = useState({ username: "", password: "" });
  const [state, setState] = useState({ busy: false, error: null });
  const firstField = useRef(null);

  useEffect(() => {
    firstField.current?.focus();
  }, []);

  const submit = async (e) => {
    e.preventDefault();
    setState({ busy: true, error: null });
    try {
      await login(f.username.trim(), f.password);
    } catch (err) {
      setState({ busy: false, error: err.message });
    }
  };

  return (
    <section className="band login">
      <form className="login-card login-form" onSubmit={submit}>
        <h1 className="h1-sm">Log in</h1>
        <p className="mute">Discover, compare and match optical frames.</p>
        <label>Username
          <input ref={firstField} name="username" autoComplete="username" required maxLength={60}
            value={f.username} onChange={(e) => setF({ ...f, username: e.target.value })} />
        </label>
        <label>Password
          <input name="password" type="password" required maxLength={128} autoComplete="current-password"
            value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} />
        </label>
        <button className="btn p" disabled={state.busy}>{state.busy ? "Logging in…" : "Log in"}</button>
        {state.error && <p className="error" role="alert">{state.error}</p>}
      </form>
    </section>
  );
}

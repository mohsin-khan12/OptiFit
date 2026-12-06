// Entry point: puts the React app on the page.
// The order of the providers matters: AuthProvider knows who is logged in, and
// Gate shows only the login screen until someone is. After login, the compare
// list and the saved frames become available to every page.
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App.jsx";
import { AuthProvider, useAuth } from "./auth.jsx";
import { CompareProvider } from "./compare.jsx";
import { FavoritesProvider } from "./favorites.jsx";
import Login from "./pages/Login.jsx";
import "./styles.css";

/** Nothing but the login screen until someone logs in (whatever the address). */
function Gate() {
  const { user, ready } = useAuth();
  if (!ready) return null;
  if (!user) {
    return (
      <>
        <header className="nav">
          <div className="wrap nav-in">
            <span className="logo">OptiFit</span>
            <span className="tag">Discover. Compare. Match.</span>
          </div>
        </header>
        <main id="main"><Login /></main>
      </>
    );
  }
  return (
    <CompareProvider>
      <FavoritesProvider>
        <App />
      </FavoritesProvider>
    </CompareProvider>
  );
}

createRoot(document.getElementById("root")).render(
  <StrictMode>
    <BrowserRouter>
      <AuthProvider>
        <Gate />
      </AuthProvider>
    </BrowserRouter>
  </StrictMode>
);

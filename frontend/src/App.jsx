import { useEffect } from "react";
import { Link, NavLink, Route, Routes, useLocation } from "react-router-dom";
import { useCompare } from "./compare.jsx";
import { useFavorites } from "./favorites.jsx";
import CompareTray from "./components/CompareTray.jsx";
import Home from "./pages/Home.jsx";
import Catalogue from "./pages/Catalogue.jsx";
import SearchPage from "./pages/SearchPage.jsx";
import Product from "./pages/Product.jsx";
import Compare from "./pages/Compare.jsx";
import Saved from "./pages/Saved.jsx";
import Login from "./pages/Login.jsx";
import { useAuth } from "./auth.jsx";
import { KittenMark } from "./components/Kitten.jsx";

function ScrollToTop() {
  const { pathname } = useLocation();
  useEffect(() => {
    window.scrollTo(0, 0);
  }, [pathname]);
  return null;
}

export default function App() {
  const { items } = useCompare();
  const saved = useFavorites();
  const { user, logout } = useAuth();
  const { pathname } = useLocation();
  return (
    <>
      <ScrollToTop />
      <a className="skip" href="#main">Skip to content</a>
      <header className="nav">
        <div className="wrap nav-in">
          <Link to="/" className="logo"><KittenMark size={36} />OptiFit</Link>
          <nav aria-label="Main">
            <NavLink to="/frames">Frames</NavLink>
            <NavLink to="/search">Search</NavLink>
            <NavLink to="/saved">
              Saved{saved.ids.length ? <span className="count">{saved.ids.length}</span> : null}
            </NavLink>
            <NavLink to="/compare">
              Compare{items.length ? <span className="count">{items.length}</span> : null}
            </NavLink>
          </nav>
          <span className="tag">Discover. Compare. Match.</span>
          <span className="who">
            {user ? (
              <>
                <span className="mute small">Hi, <b className="ink">{user.username}</b></span>
                <button className="linkish small" onClick={logout}>Log out</button>
              </>
            ) : pathname !== "/login" ? (
              <Link className="btn s login-btn" to={`/login?next=${encodeURIComponent(pathname)}`}>Log in</Link>
            ) : null}
          </span>
        </div>
      </header>
      <main id="main">
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/frames" element={<Catalogue />} />
          <Route path="/frames/:id" element={<Product />} />
          <Route path="/search" element={<SearchPage />} />
          <Route path="/compare" element={<Compare />} />
          <Route path="/saved" element={<Saved />} />
          <Route path="/login" element={<Login />} />
          <Route path="*" element={<NotFound />} />
        </Routes>
      </main>
      <CompareTray />
      <footer className="band foot-band">
        <div className="wrap foot">
          <span><b className="serif">OptiFit</b> · Optical frames from five houses</span>
          <span>
            <Link to="/frames">Catalogue</Link> · <Link to="/search">Search</Link> · <Link to="/saved">Saved</Link> · <Link to="/compare">Compare</Link>
          </span>
          <span>MAAI-7102 course project, 2026. Reviews marked “sample” are generated.</span>
        </div>
      </footer>
    </>
  );
}

function NotFound() {
  return (
    <section className="band">
      <div className="wrap">
        <h1>Page not found</h1>
        <p className="lead">
          That page does not exist. <Link to="/frames">Browse all frames</Link>.
        </p>
      </div>
    </section>
  );
}

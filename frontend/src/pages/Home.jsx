// The home page: a search bar, a featured frame and a few popular frames.
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, mm } from "../api.js";
import { ErrorNote, Loading, ProductCard, SearchBar } from "../components/bits.jsx";

const HERO_ID = 611; // Gregory Peck by Oliver Peoples

export default function Home() {
  const [popular, setPopular] = useState(null);
  const [hero, setHero] = useState(null);
  const [facets, setFacets] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    api.products({ sort: "featured", page_size: 8 }).then((r) => setPopular(r.items)).catch((e) => setError(e.message));
    api.product(HERO_ID).then(setHero).catch(() => setHero(false));
    api.facets().then(setFacets).catch(() => {});
  }, []);

  return (
    <>
      <section className="band">
        <div className="wrap hero">
          <div>
            <h1>Find your next frames by describing them.</h1>
            <p className="lead">
              Search {facets ? facets.total.toLocaleString() : "1,233"} optical frames from Oliver Peoples, Ray-Ban,
              Oakley, Tom Ford and Garrett Leight in your own words.
            </p>
            <SearchBar autoFocus />
          </div>
          {hero && (
            <Link to={`/frames/${hero.id}`} className="hpic">
              <div className="well">
                <img src={hero.images?.[0]?.large || hero.thumbnail} alt={`${hero.name} by ${hero.brand}`} />
              </div>
              <p className="cap">
                {hero.name} by {hero.brand}. {hero.material} in {hero.colour?.toLowerCase()}, {mm(hero.lens_width)} lens.
              </p>
            </Link>
          )}
        </div>
      </section>

      <section className="band sec">
        <div className="wrap">
          <div className="rhead">
            <h2>Popular this week</h2>
            <Link to="/frames" className="ulink">Browse all frames</Link>
          </div>
          {error ? <ErrorNote error={error} /> : !popular ? <Loading /> : (
            <div className="grid">{popular.map((p) => <ProductCard key={p.id} p={p} />)}</div>
          )}
        </div>
      </section>

      {facets && (
        <section className="band sec">
          <div className="wrap">
            <div className="rhead"><h2>Shop by house</h2></div>
            <div className="houses">
              {facets.brand.map((b) => (
                <Link key={b.value} to={`/frames?brand=${encodeURIComponent(b.value)}`} className="house">
                  <span className="serif">{b.value}</span>
                  <span className="mute">{b.count} frames</span>
                </Link>
              ))}
            </div>
            <div className="rhead" style={{ marginTop: 48 }}><h2>Shop by shape</h2></div>
            <div className="chips">
              {facets.shape.map((s) => (
                <Link key={s.value} className="chip" to={`/frames?shape=${encodeURIComponent(s.value)}`}>
                  {s.value} <span className="mute">{s.count}</span>
                </Link>
              ))}
            </div>
          </div>
        </section>
      )}
    </>
  );
}

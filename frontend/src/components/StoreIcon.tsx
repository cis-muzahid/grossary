function Icon({name}:{name:'search'|'cart'|'user'|'pin'|'arrow'|'close'|'minus'|'plus'}){
  const paths:Record<string,JSX.Element>={
    search:<><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></>,
    cart:<><path d="M3 4h2l2.4 11.2a2 2 0 0 0 2 1.6h7.8a2 2 0 0 0 2-1.6L21 7H6"/><circle cx="10" cy="20" r="1"/><circle cx="18" cy="20" r="1"/></>,
    user:<><circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/></>,
    pin:<><path d="M20 10c0 5-8 11-8 11S4 15 4 10a8 8 0 1 1 16 0Z"/><circle cx="12" cy="10" r="2.5"/></>,
    arrow:<><path d="M5 12h13"/><path d="m13 6 6 6-6 6"/></>,
    close:<><path d="m6 6 12 12"/><path d="m18 6-12 12"/></>,
    minus:<path d="M5 12h14"/>,
    plus:<><path d="M12 5v14"/><path d="M5 12h14"/></>,
  };
  return <svg className={`store-icon store-icon-${name}`} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">{paths[name]}</svg>;
}

export {Icon};

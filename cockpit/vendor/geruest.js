// TÆLLA Labs Cockpit – Grundgerüst (12.12.2026), Rahmen von monitor.html:
//   geruestBauen()            füllt #laufbox (Log-Fenster) und misst die Kopfleiste
//   stageLeiste(kette, opt)   füllt #kette (Stage-Leiste links)
//   logFenster(lauf, opt)     füllt #laufinfo und #log (Log rechts); Abfrage-Takt bleibt in laufZeigen() der Seite
(function(){
  const $=id=>document.getElementById(id);
  const esc=s=>String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
  const schmal=matchMedia("(max-width:1200px)");
  let amEnde=true,lauf=null;                       // amEnde: Auto-Scroll an; lauf: Start des gezeigten Laufs

  // ---------- Leiste und Log ein-/ausblenden über die Symbole in der Kopfleiste (gemerkt; schmal startet das Log zu)
  function gemerkt(k){try{return localStorage.getItem(k)!=="0";}catch(e){return true;}}
  function merken(k,auf){try{localStorage.setItem(k,auf?"1":"0");}catch(e){}}
  function zeigen(id,klasse,auf,was){
    document.body.classList.toggle(klasse,!auf);
    const b=$(id),t=`${was} ${auf?"ausblenden":"einblenden"}`;b.title=t;b.setAttribute("aria-label",t);b.setAttribute("aria-expanded",auf);
  }
  function leiste(auf){zeigen("knopfleiste","leiste-zu",auf,"Stage-Leiste");}
  function klappen(auf){zeigen("knopflog","log-zu",auf,"Log");if(auf&&amEnde)ansEnde();}
  window.leisteKlappen=function(auf){merken("leisteAuf",auf);leiste(auf);};
  window.logKlappen=function(auf){if(!schmal.matches)merken("logAuf",auf);klappen(auf);};
  const symbol=x=>`<svg viewBox="0 0 20 20" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" aria-hidden="true"><rect x="2.5" y="4" width="15" height="12" rx="2.5"/><path d="M${x} 7v6"/></svg>`;
  function ansEnde(){const p=$("log");p.scrollTop=p.scrollHeight;amEnde=true;$("logende").hidden=true;}
  window.logAnsEnde=ansEnde;

  window.geruestBauen=function(){
    $("laufbox").innerHTML=`<h2>Log</h2>
     <div id="laufknoepfe"></div><div id="laufinfo"><div class="klein">kein Lauf</div></div><div id="logfs"></div><pre id="log">–</pre>
     <button class="logende" id="logende" onclick="logAnsEnde()" hidden>↓ ans Ende</button>`;
    const kopf=document.querySelector("header");
    kopf.insertAdjacentHTML("afterbegin",`<button class="fenster" id="knopfleiste" onclick="leisteKlappen(document.body.classList.contains('leiste-zu'))">${symbol(6)}</button>`);
    kopf.insertAdjacentHTML("beforeend",`<button class="fenster" id="knopflog" onclick="logKlappen(document.body.classList.contains('log-zu'))">${symbol(14)}<span class="dot" id="logpunkt"></span></button>`);
    const p=$("log");
    p.addEventListener("scroll",()=>{if(!p.clientHeight)return;                     // eingeklappt: nichts merken
      amEnde=p.scrollHeight-p.scrollTop-p.clientHeight<12;$("logende").hidden=amEnde;});
    leiste(gemerkt("leisteAuf"));klappen(!schmal.matches&&gemerkt("logAuf"));
    schmal.addEventListener("change",()=>klappen(!schmal.matches&&gemerkt("logAuf")));
    const messen=()=>document.documentElement.style.setProperty("--kopf",kopf.offsetHeight+"px");
    messen();new ResizeObserver(messen).observe(kopf);
  };

  // ---------- Stage-Leiste. opt: book_id, aktiv (Stage oder „werk“), alle (mitlaufende zeigen), halt(stage) -> wartende Mitläufer
  window.stageLeiste=function(kette,opt){
    const L=kette.filter(k=>!k.mitlaufend_in||opt.alle),da=new Set(L.map(k=>k.stage));
    const ziel=k=>k.mitlaufend_in||k.nachbar,link=st=>`#${esc(opt.book_id)}/${esc(st)}`;
    const zeile=k=>{
      const ver=ziel(k),akt=k.stage==opt.aktiv?"akt":"",text=`<span class="nr">${esc(k.stage)}.</span><span class="name">${esc(k.name)}${k.veraltet?" ↻":""}</span>`;
      const alt=k.veraltet?" – veraltet, neu laufen lassen":"";
      if(ver)return `<a class="mit ${esc(k.zustand)} ${akt} ${k.veraltet?"veraltet":""}" title="${esc(k.stage)} ${esc(k.name)}: ${esc(k.zustand)} – läuft automatisch mit ${esc(ver)}${alt}" href="${link(k.mitlaufend_in?k.stage:ver)}">${text}</a>`;
      const h=opt.halt(k.stage),zu=h.length?(h.some(m=>m.zustand=="stopp")?"stopp":"mensch"):k.zustand;
      return `<a class="${esc(zu)} ${akt} ${k.veraltet?"veraltet":""}" title="${esc(k.stage)} ${esc(k.name)}: ${esc(k.zustand)}${h.length?" – automatische Prüfung wartet: "+h.map(m=>esc(m.name)).join(", "):""}${alt}" href="${link(k.stage)}">${text}</a>`;
    };
    // Mitläufer direkt unter ihrer Nachbar-Stage; fehlt diese in der Leiste, an ihrer eigenen Stelle
    $("kette").innerHTML=`<a class="werk ${opt.aktiv=="werk"?"akt":""}" title="Bestellung, Kosten, Protokoll, Kuration, Datenfluss, Archiv" href="${link("werk")}">Werk</a>`+L.filter(k=>!da.has(ziel(k))).map(k=>zeile(k)+L.filter(m=>ziel(m)==k.stage).map(zeile).join("")).join("");
    const a=$("kette").querySelector(".akt"),n=$("kette").closest(".leiste");
    if(a&&n){const r=a.getBoundingClientRect(),b=n.getBoundingClientRect();
      if(r.top<b.top||r.bottom>b.bottom)n.scrollTop+=r.top-b.top-b.height/2;}
  };

  // ---------- Log-Fenster. l = Antwort von /lauf (oder null); opt: kette (Namen), ampel (laufende Stage)
  function dauer(l){
    const s=Math.max(0,Math.round(((l.ende?new Date(l.ende):new Date())-new Date(l.start))/1000));
    const z=n=>String(n).padStart(2,"0"),h=Math.floor(s/3600),m=Math.floor(s/60)%60;
    return h?`${h}:${z(m)}:${z(s%60)} h`:`${m}:${z(s%60)} min`;
  }
  function stageText(l,opt){
    const c=String(l.cmd||""),name=st=>{const k=(opt.kette||[]).find(x=>x.stage==st);return k?`${st}. ${k.name}`:`Stage ${st}`;};
    const nur=c.match(/pipeline\.s(\d{3})_|--only[ =](\d{3})/),ab=c.match(/--from[ =](\d{3})/);
    const t=nur?name(nur[1]||nur[2]):ab?"Kette ab "+name(ab[1]):/run\.py/.test(c)?"Kette":l.art||"Lauf";
    const jetzt=l.laeuft&&!nur?((opt.ampel||{}).laufend||[]).map(x=>x.stage).filter(Boolean):[];
    return t+(jetzt.length?" · gerade "+jetzt.map(name).join(", "):"");
  }
  window.logFenster=function(l,opt){
    const p=$("log"),punkt=$("logpunkt");
    if(!l){$("laufinfo").innerHTML=`<div class="klein">kein Lauf</div>`;p.textContent="–";punkt.className="dot";lauf=null;amEnde=true;$("logende").hidden=true;return;}
    const art=l.laeuft?"laeuft":l.gestoppt?"abbruch":l.ueberholt?"erledigt":l.deutung||"offen";   // erledigt: alter Stopp, Gates heute frei
    const wort={laeuft:"läuft",abbruch:"abgebrochen",frei:"fertig",mensch:"fertig – wartet auf Entscheidung",stopp:"fertig – Stopp",erledigt:`alter Lauf – ${l.deutung=="mensch"?"Entscheidung":"Stopp"} inzwischen erledigt`,fehler:`Fehler (Exit ${l.exit})`}[art]||"beendet – Ergebnis nicht im Log";
    $("laufinfo").innerHTML=`<div class="logstage">${esc(stageText(l,opt||{}))}</div>
     <div class="logzeile"><span class="z ${esc(art)}">${esc(wort)}</span><span class="klein">Laufzeit ${dauer(l)}</span></div>
     <div class="klein">${esc(l.art||"letzter Lauf")} · Start ${esc(String(l.start||"").replace("T"," ").slice(0,16))}</div>
     <div class="klein"><a href="/datei?p=${encodeURIComponent(l.logdatei||"")}" target="_blank">ganzes Log öffnen</a></div>`;
    punkt.className="dot "+art;
    if(lauf!==l.start){lauf=l.start;amEnde=true;}                                    // neuer Lauf: wieder mitlaufen
    if(p.textContent!==l.log)p.textContent=l.log;                                    // nur bei Änderung (Markierung bleibt)
    if(amEnde)ansEnde();
  };
})();

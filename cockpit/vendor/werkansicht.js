// TÆLLA Labs Cockpit – was früher die Einzeltitel-Seite (werk.html) zeigte (12.12.2026), jetzt Teil des Monitors:
//   werkansichtZeigen()  Eintrag „Werk“ in der Stage-Leiste (#<book-id>/werk): Bestellung, Kosten, Protokoll, Kuration, Datenfluss, Archiv
//   stageDetails(s)      Stage-Kopf „Ausnahme und Details“: zurücksetzen, Override, Entscheidung je Teil, Regler, Prüfwerte, Manifeste
//   laufKnoepfe()        Laufsteuerung im Log-Fenster (#laufknoepfe)
// Nutzt M, LAUF, $, esc, zb, api, B, laden, laufZeigen, laufLos, HALT, mitHalt aus monitor.html.
const usd=k=>k&&k.usd!=null?("$"+k.usd.toFixed(k.usd<1?3:2)):"";
const zeitKurz=t=>esc(String(t||"").slice(0,16).replace("T"," "));

// ---------- Werk-Ansicht
function werkansichtZeigen(){
  const d=M,b=d.bestellung||{},n=d.naechster,nz=n&&(n.monitor||n.stage),link=st=>`#${esc(d.book_id)}/${esc(st)}`;
  const prod=(b.produkte||[]).map(p=>`${p.sprache}:${p.inhalt}${p.stufe?":"+p.stufe:""}:${(p.kanaele||[]).join(",")}`).join(" · ");
  const kosten=d.stages.filter(s=>s.kosten&&s.kosten.usd),weg=d.stages.filter(s=>!s.bestellt);
  $("inhalt").innerHTML=`<div class="werkraster"><section>
   <div class="box"><h2>${esc(d.titel)} <span class="klein">${esc(d.book_id)}</span>${d.modus&&d.modus.aktiv?' <span class="z frei" title="Verarbeitung nur in der EU (Monitor 095)">EU-Modus</span>':""}</h2>
    <div>Bestellung: ${esc(prod)||"–"} <span class="klein">(${esc(b.quellsprache)}→${esc((b.zielsprachen||[]).join(","))}, Mandant ${esc(b.mandant)})</span> <a href="${link("095")}">ändern</a></div>
    ${d.bestellung_fehler.length?`<div class="err">${d.bestellung_fehler.map(esc).join("<br>")}</div>`:""}
    <div>Nächster Schritt: ${n?`<b>${esc(nz)}</b> ${n.monitor!=n.stage?`– automatische Prüfung „${esc((d.stages.find(x=>x.stage==n.stage)||{}).name||"")}“ `:""}${zb(n.zustand)}${n.grund!=n.zustand?" "+esc(n.grund):""}${n.ruecksprung?" → Rücksprung "+esc(n.ruecksprung):""}`:"<b>alles frei</b>"}</div>
    <div class="klein">Status aktualisiert ${zeitKurz(d.aktualisiert)||"–"}${d.status_vorhanden?"":" <span class='err'>(status.json fehlt)</span>"} · Nutzer ${esc(d.wer)} (${esc(d.rolle)}) · darf: ${Object.entries(d.rechte).filter(([k,v])=>v.ok).map(([k])=>esc(k)).join(", ")||"nichts"}</div>
    ${n?`<div class="akt"><a class="knopf haupt" href="${link(nz)}">→ ${esc(nz)} öffnen</a></div>`:""}</div>
   <div class="box"><h2>Kosten <span class="klein">Ist, gesamt ${usd(d.kosten_gesamt)||"0"}</span></h2>
    ${kosten.length?`<table>${kosten.map(s=>`<tr><td><a href="${link(s.stage)}">${esc(s.stage)}. ${esc(s.name)}</a></td><td style="text-align:right">${usd(s.kosten)}</td></tr>`).join("")}</table>`:'<div class="klein">noch keine</div>'}
    ${weg.length?`<details><summary class="klein">Nicht bestellte Stages (${weg.length})</summary>${weg.map(s=>`<div><a href="${link(s.stage)}">${esc(s.stage)}. ${esc(s.name)}</a> ${zb(s.zustand)}</div>`).join("")}</details>`:""}</div>
   <div class="box"><h2>Protokoll</h2><div class="werkliste"><table>${d.protokoll.map(p=>`<tr><td class="klein">${esc((p.wann||"").slice(5,16).replace("T"," "))}</td><td>${esc(p.wer)}</td><td>${esc(p.aktion)} ${esc(p.stage||"")}${p.scope?"/"+esc(p.scope):""}</td><td>${p.von?esc(p.von)+"→"+esc(p.nach):""}</td><td class="klein">${esc(p.grund||"")}</td></tr>`).join("")}</table></div></div>
  </section><section>
   <div class="box"><h2>Anderes Werk öffnen</h2><div class="akt"><input id="werkwahl" list="werkeliste" size="30" placeholder="Book-ID"><datalist id="werkeliste"></datalist>
     <button onclick="werkWechseln()">Öffnen</button><label class="klein"><input type="checkbox" id="archivF" onchange="werkeLaden()"> Archiv anzeigen</label></div></div>
   <div class="box"><h2>Kuration <span class="klein" id="kurZahl"></span></h2><div id="kuration"></div></div>
   <div class="box"><h2>Datenfluss</h2><div id="datenfluss"><button onclick="datenflussZeigen()">Bericht anzeigen</button> <span class="klein">wohin Werkdaten übermittelt wurden (Anbieter, Land, Zweck)</span></div></div>
   <div class="box"><h2>Archiv</h2><div id="archiv"></div></div>
  </section></div>`;
  $("werkwahl").onkeydown=e=>{if(e.key=="Enter")werkWechseln();};
  archivZeigen();werkeLaden();kurLaden(false);
}
async function werkeLaden(){const w=await api("/api/werke"+($("archivF")&&$("archivF").checked?"?archiv=1":"")),el=$("werkeliste");if(el)el.innerHTML=w.map(x=>`<option value="${esc(x)}">`).join("");}
function werkWechseln(){const id=$("werkwahl").value.trim();if(id)location.hash=encodeURIComponent(id)+"/werk";}

// ---------- Werk archivieren / wiederherstellen (28.11.2026, pipeline/werk_archiv.py)
function archivZeigen(){
  const a=M.archiv||{},e=a.archiviert;
  if(e){$("archiv").innerHTML=`<div class="err"><b>Archiviert</b> ${zeitKurz(e.datum)} von ${esc(e.wer)} (${esc(e.rolle||"")}) – ${esc(e.grund)}</div>
    <div class="klein">Ordner ${esc(e.ordner)} · vorher ${esc(e.herkunft)}${e.autor_ordner_mit?" · Autor-Ordner mit archiviert":""}${e.katalog_offen?' · <span class="err">Katalogeintrag war beim Archivieren noch freigeschaltet (manuell in Monitor 710 zurückziehen)</span>':""}</div>
    <div class="akt"><input type="text" id="a_grund" placeholder="Grund (Pflicht)"> <button onclick="archivWieder()">Wiederherstellen</button></div>`;return;}
  const gr=(a.gruende||[]).filter(g=>g),sperre=!a.ok;
  $("archiv").innerHTML=`<div class="klein">Nimmt das Werk aus Werk-Katalog, Startseite und Titelwechsel; der Ordner wird nach archive/werke/ verschoben (nicht gelöscht), Wiederherstellen jederzeit.</div>
   ${a.ausgeliefert?`<div class="err">Werk ist ausgeliefert (710 abgeschlossen) – zweite Bestätigung nötig.</div>`:""}
   ${(a.hinweise||[]).map(h=>`<div class="err">${esc(h)}</div>`).join("")}
   ${gr.length?`<div class="err">${gr.map(esc).join("<br>")}</div>`:""}
   <div class="akt"><input type="text" id="a_grund" placeholder="Grund (Pflicht)" ${sperre?"disabled":""}> <button onclick="archivLos()" ${sperre?"disabled":""}>Werk archivieren</button></div>`;
}
async function archivLos(){
  const a=M.archiv||{},grund=$("a_grund").value.trim();
  if(!grund){alert("Grund ist Pflicht");$("a_grund").focus();return;}
  if(!confirm(`Werk ${M.book_id} archivieren?\n\nGrund: ${grund}\nDer Werkordner wird nach archive/werke/ verschoben; das Werk verschwindet aus den Auswahllisten (Filter „Archiv anzeigen“ zeigt es wieder).`))return;
  let bestaetigt=false;
  if(a.ausgeliefert){
    if(!confirm(`ZWEITE BESTÄTIGUNG: ${M.book_id} ist bereits ausgeliefert (710 abgeschlossen).`+
      (a.katalog_offen?`\n\nDer Katalogeintrag ist noch freigeschaltet und wird NICHT automatisch zurückgenommen – das ist manuell in Monitor 710 („Zurückziehen“) nötig.`:"")+`\n\nTrotzdem archivieren?`))return;
    bestaetigt=true;
  }
  const r=await api(`/api/werk/${B()}/archivieren`,{grund,bestaetigt,wer:$("wer").value});
  if(!r.ok){alert(r.fehler);return;}
  alert(`Archiviert: ${r.eintrag.ordner}`+(r.hinweise&&r.hinweise.length?"\n\n"+r.hinweise.join("\n"):""));
  laden();
}
async function archivWieder(){
  const grund=$("a_grund").value.trim();
  if(!grund){alert("Grund ist Pflicht");$("a_grund").focus();return;}
  if(!confirm(`Werk ${M.book_id} wiederherstellen (Ordner zurück nach ${M.archiv.archiviert.herkunft})?`))return;
  const r=await api(`/api/werk/${B()}/wiederherstellen`,{grund,wer:$("wer").value});
  if(!r.ok){alert(r.fehler);return;}
  laden();
}

// ---------- Datenfluss-Bericht (28.11.2026, pipeline/datenfluss.py)
async function datenflussZeigen(){
  const r=await api(`/api/werk/${B()}/datenfluss`),el=$("datenfluss");if(!el)return;
  el.innerHTML=`<div>${r.gruppen.length?(r.nur_eu?'<span class="z frei">Alle Übermittlungen in der EU</span>':'<span class="z mensch">Übermittlungen auch außerhalb der EU</span>'):"Noch keine Übermittlungen."}
     ${M.modus&&M.modus.aktiv?' · EU-Modus aktiv':""}</div>
    ${r.gruppen.length?`<table style="margin-top:6px"><tr><th>Anbieter</th><th>Firmensitz</th><th>Verarbeitung</th><th>Modell</th><th>Zweck</th><th>Stages</th><th>Aufrufe</th><th>Zeitraum</th></tr>
    ${r.gruppen.map(g=>`<tr><td>${esc(g.anbieter)}${g.abgeleitet?' <span class="klein" title="vor Beginn des Protokolls, aus dem Kostenprotokoll abgeleitet">*</span>':""}</td><td>${esc(g.sitz)}</td>
      <td>${g.region=="EU"?'<span class="z frei">EU</span>':esc(g.region)}</td>
      <td class="klein">${(g.versionen||[]).length?`<span title="vom Anbieter gemeldete Modellversion">${esc(g.versionen.join(", "))}</span>`:esc((g.modelle||[]).join(", "))}</td><td class="klein">${esc(g.zwecke.join(", "))}</td><td class="klein">${esc(g.stages.join(", "))}</td>
      <td>${g.aufrufe.toLocaleString("de-DE")}</td><td class="klein">${zeitKurz(g.von)} – ${zeitKurz(g.bis)}</td></tr>`).join("")}</table>`:""}
    <div class="klein">Protokoll seit ${zeitKurz(r.seit)||"–"} (${r.zeilen} Einträge)${r.abgeleitet?` · * ${r.abgeleitet} frühere Aufrufe aus dem Kostenprotokoll abgeleitet`:""} ·
     <a href="/api/werk/${B()}/datenfluss" target="_blank">als Datei öffnen</a></div>`;
}

// ---------- Kuration: Mock-up + App zusammengeführt (AP Kuration Android)
let KUR=null;
async function kurLaden(abgleich){
  const id=M.book_id,url=`/api/werk/${B()}/kuration`;let hinweis="";
  $("kuration").innerHTML='<span class="klein">'+(abgleich?"hole aus dem Bucket und transkribiere …":"lade …")+'</span>';
  let liste;
  if(abgleich){const r=await api(url,{aktion:"abgleich",wer:$("wer").value});liste=r.liste;
    const b=r.bucket||{},w=r.whisper||{};
    hinweis=`<div class="klein">Bucket: ${b.fehler?`<span class="err">${esc(b.fehler)}</span>`:`${b.neu||0} neu`} · Transkription: ${w.fehler?`<span class="err">${esc(w.fehler)}</span>`:esc(w.hinweis||((w.transkribiert||0)+" neu"))}</div>`;
  }else liste=await api(url);
  if(M.book_id!=id||!$("kuration"))return;                                          // inzwischen gewechselt
  KUR=liste;kurZeigen(hinweis);
}
function kurZeile(p){
  const erl=p.status=="erledigt",dat=encodeURIComponent;
  const kats=Object.entries(KUR.kategorien).map(([k,n])=>`<option value="${esc(k)}" ${k==p.kategorie?"selected":""}>${esc(n)}</option>`).join("");
  return `<div class="kur-p ${erl?"erl":""}">
   <label><input type="checkbox" ${erl?"checked":""} onchange="kurSetzen('${esc(p.id)}',{status:this.checked?'erledigt':'offen'})"> <b>${esc(p.tag_id||"–")}</b>
   <span class="klein">${esc(p.sprache)} · ${esc(p.art)} · ${esc(p.quelle)}${p.sekunde!=null?" · "+p.sekunde+" s":""}</span></label>
   <div>${esc(p.text)}</div>
   ${p.notiz?`<div>Notiz: ${esc(p.notiz)}</div>`:""}
   ${p.notiz_vorschlag?`<div class="klein">Aufnahme (Transkript, Vorschlag): <i>${esc(p.notiz_vorschlag)}</i> <a href="#" onclick="kurSetzen('${esc(p.id)}',{notiz:${esc(JSON.stringify(p.notiz_vorschlag))}});return false">als Notiz übernehmen</a></div>`:""}
   <div class="klein">
    Kategorie <select onchange="kurSetzen('${esc(p.id)}',{kategorie:this.value})">${kats}</select>
    ${p.hoerprobe?`Satz <audio controls preload="none" src="/datei?p=${dat(p.hoerprobe)}" style="height:24px;vertical-align:middle"></audio>`:""}
    ${p.aufnahme?`Aufnahme <audio controls preload="none" src="/datei?p=${dat(p.aufnahme)}" style="height:24px;vertical-align:middle"></audio>`:""}
   </div></div>`;
}
function kurZeigen(hinweis){
  const d=KUR;if(!d||!$("kuration"))return;
  if(d.fehler){$("kuration").innerHTML=`<span class="err">${esc(d.fehler)}</span>`;return;}
  $("kurZahl").textContent=`offen ${d.offen} · erledigt ${d.erledigt}`;
  const grp=erl=>{const g={};d.posten.filter(p=>(p.status=="erledigt")==erl).forEach(p=>(g[p.kategorie_name]=g[p.kategorie_name]||[]).push(p));
    return Object.entries(g).map(([k,ps])=>`<h3>${esc(k)} (${ps.length})</h3>`+ps.map(kurZeile).join("")).join("")||'<span class="klein">nichts</span>';};
  $("kuration").innerHTML=`${hinweis||""}<div><button onclick="kurLaden(true)">Abgleich (Bucket + Transkription)</button>
   <a href="/api/werk/${B()}/kuration.md" target="_blank">Markdown</a> · <a href="/api/werk/${B()}/kuration.docx">Word</a></div>
   <h3>Offen</h3>${grp(false)}<details><summary>Erledigt (${d.erledigt})</summary>${grp(true)}</details>`;
}
async function kurSetzen(id,felder){
  const url=`/api/werk/${B()}/kuration`;
  await api(url,{aktion:"setzen",id,wer:$("wer").value,...felder});KUR=await api(url);kurZeigen();
}

// ---------- Stage-Kopf: Ausnahme und Details
function stageDetails(s){
  const liste=(t,a)=>a&&a.length?`<div><b>${t}:</b> ${a.map(esc).join("<br>")}</div>`:"";
  const metr=m=>{const e=Object.entries(m||{});return e.length?"<table>"+e.map(([k,v])=>`<tr><td>${esc(k)}</td><td>${esc(v&&typeof v=="object"?JSON.stringify(v):v)}</td></tr>`).join("")+"</table>":"";};
  const teile=Object.entries(s.teile||{});
  return `<details class="ausnahme"><summary>Ausnahme und Details – zurücksetzen, Override${teile.length?`, ${teile.length} Teile`:""}${s.regler?", Regler":""}${s.override?' · <span class="err">Override aktiv</span>':""}</summary>
   <div class="klein" style="margin-top:6px">Gate ${esc(s.gate||"–")} · ${esc(s.wer||"")} ${zeitKurz(s.wann)} · Versuche ${esc(s.versuche)}${s.sprachen?" · Sprachen "+esc(s.sprachen.join(",")):""}${(s.vorgaenger||[]).length?" · nach "+esc(s.vorgaenger.join(",")):""}${s.kosten?" · Kosten "+usd(s.kosten):""}</div>
   ${s.bedarf_abweichung?`<div class="err">Bedarf laut Bestellung passt nicht zum Status.</div>`:""}
   ${(s.fehlende_teile||[]).length?`<div>Teile laut Bestellung offen: ${esc(s.fehlende_teile.join(", "))}</div>`:""}
   ${(s.veraltet||[]).length?`<div>veraltet nach: ${esc(s.veraltet.map(v=>v[0]+" ("+v[1].slice(5,16)+")").join(", "))}</div>`:""}
   ${s.override?`<div class="err">Override ${esc(s.override.wer)}: ${esc(s.override.von)} – ${esc(s.override.grund)}</div>`:""}
   ${ausnahmeZeile(s,null,s.zustand)}
   ${Object.keys(s.metriken||{}).length?`<details class="teil"><summary>Prüfwerte (${Object.keys(s.metriken).length})</summary>${metr(s.metriken)}</details>`:""}
   ${teile.map(([sc,t])=>`<details class="teil" ${HALT.includes(t.zustand)?"open":""}><summary>${esc(sc)} ${zb(t.zustand)} <span class="klein">${esc(t.gate||"")}</span></summary>
     ${liste("Gründe",t.gruende)}${t.ruecksprung?`<div>Rücksprung: ${esc(t.ruecksprung)}</div>`:""}${liste("Hinweise",t.hinweise)}${metr(t.metriken)}${ausnahmeZeile(s,sc,t.zustand)}</details>`).join("")}
   ${(s.manifeste||[]).length?`<div class="klein">Manifeste: ${s.manifeste.map(m=>`<a target="_blank" href="/datei?p=${encodeURIComponent(m.datei)}">${esc(m.datei.split("/").pop())}</a>`).join(" · ")}</div>`:""}
   ${s.regler?reglerHtml(s):""}</details>`;
}
// Freigeben/Anhalten der ganzen Stage steht im Kasten „Entscheidung nötig“; hier nur je Teil sowie „offen“
function ausnahmeZeile(s,sc,z){
  const r=M.rechte,k=`${s.stage}_${sc||""}`.replace(/[^\w]/g,"_"),scope=sc?`'${esc(sc)}'`:"null";let b="";
  if(z=="mensch"&&r.entscheiden.ok)b+=(!sc?["offen"]:s.nur_kosten?["stopp","offen"]:["frei","stopp","offen"]).map(n=>`<button onclick="ausnahme('entscheiden','${s.stage}',${scope},'${n}','${k}')">${n}</button>`).join("");
  if(r.zuruecksetzen.ok&&z!="entfaellt"&&z!="offen")b+=`<button onclick="ausnahme('zuruecksetzen','${s.stage}',${scope},null,'${k}')">zurücksetzen</button>`;
  if(r.override.ok)b+=`<select id="ov_${k}">${["frei","stopp","offen","entfaellt"].map(n=>`<option>${n}</option>`).join("")}</select><button onclick="ausnahme('override','${s.stage}',${scope},$('ov_${k}').value,'${k}')">Override</button>`;
  return b?`<div class="akt">${sc?"":"<b>Stage:</b>"}<input type="text" id="gr_${k}" placeholder="Grund (Pflicht)">${b}</div>`:"";
}
async function ausnahme(art,stage,scope,nach,k){
  const grund=$("gr_"+k).value.trim();if(!grund){alert("Grund ist Pflicht");$("gr_"+k).focus();return;}
  const r=await api(`/api/werk/${B()}/aktion`,{art,stage,scope,nach,grund,wer:$("wer").value});
  if(!r.ok)alert(r.fehler);else if(r.hinweis)alert(r.hinweis);laden();
}
const reglerId=(st,x)=>`rg_${st}_${x.flag.replace(/\W/g,"")}`;
function reglerHtml(s){
  const f=s.regler.felder.map(x=>{const id=reglerId(s.stage,x),h=x.hilfe?` <span class="klein">${esc(x.hilfe)}</span>`:"";
    if(x.typ=="schalter")return `<label><input type="checkbox" id="${id}"> ${x.flag}${h}</label>`;
    if(x.typ=="liste")return `<label>${x.flag}${h}<textarea id="${id}"></textarea></label>`;
    if(x.typ=="wahl")return `<label>${x.flag} <select id="${id}"><option></option>${x.werte.map(v=>`<option>${v}</option>`).join("")}</select>${h}</label>`;
    return `<label>${x.flag} <input type="text" id="${id}" size="12">${h}</label>`;}).join("");
  return `<details class="regler teil"><summary>Regler ${s.stage} <span class="klein">(${esc(s.regler.modul)})</span></summary>${f}<div class="akt"><button onclick="reglerLos()">Ausführen …</button></div></details>`;
}
async function reglerLos(){
  const s=M.stage,werte={};
  for(const x of s.regler.felder){const el=$(reglerId(s.stage,x));werte[x.flag]=x.typ=="schalter"?el.checked:el.value;}
  const body={stage:s.stage,werte,wer:$("wer").value},url=`/api/werk/${B()}/regler`;
  const v=await api(url,{...body,nur_vorschau:true});
  if(!v.ok){alert(v.fehler);return;}
  if(!confirm("Ausführen?\n\n"+v.cmd))return;
  const r=await api(url,body);
  if(!r.ok)alert(r.fehler);else laufZeigen(r.lauf);
}

// ---------- Laufsteuerung im Log-Fenster. Nur neu zeichnen, wenn sich etwas ändert (Auswahl bleibt beim Abfragen stehen)
let laufKnKey=null;
function laufKnoepfe(){
  const el=$("laufknoepfe");if(!el||!M)return;
  const ok=M.rechte.lauf,n=M.naechster||{},laeuft=!!(LAUF&&LAUF.laeuft),akt=(M.stage||{}).stage||n.monitor||n.stage;
  const key=JSON.stringify([M.book_id,ok,n.ruecksprung,laeuft,akt,M.run_mode]);if(key===laufKnKey)return;laufKnKey=key;
  if(!ok.ok){el.innerHTML=`<span class="err klein">${esc(ok.grund)}</span>`;return;}
  if(laeuft){el.innerHTML=`<button class="haupt" onclick="laufStop()">Lauf stoppen</button>`;return;}
  el.innerHTML=`<button onclick="laufLos('fortsetzen',null,liveAn())">Kette fortsetzen</button>
   ${n.ruecksprung?`<button onclick="laufLos('ab','${esc(n.ruecksprung)}',liveAn())">ab Rücksprung ${esc(n.ruecksprung)}</button>`:""}
   <span class="laufwahl"><select id="von" aria-label="Stage">${M.kette.map(k=>`<option value="${esc(k.stage)}" ${k.stage==akt?"selected":""}>${esc(k.stage)}. ${esc(k.name)}</option>`).join("")}</select><button onclick="laufLos('ab',$('von').value,liveAn())" title="Kette ab dieser Stage laufen lassen">ab hier</button><button onclick="laufLos('nur',$('von').value,liveAn())" title="nur diese Stage laufen lassen">nur diese</button></span>
   ${M.run_mode=="live"?`<span class="klein">Modus live – Läufe können kosten</span>`:`<label class="klein"><input type="checkbox" id="live"> live (kann kosten)</label>`}`;
}
function liveAn(){return !!($("live")&&$("live").checked);}
async function laufStop(){
  if(!confirm("Laufenden Lauf abbrechen?"))return;
  await api(`/api/werk/${B()}/stop`,{});
}

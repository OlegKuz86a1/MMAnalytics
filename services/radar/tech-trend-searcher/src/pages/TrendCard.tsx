import { Link, useParams } from "react-router-dom";
import { sourceById, trendById, trendTrust, uniqueSources } from "../data";
import { useApp } from "../state";
import { Button, Sparkline, statusBadge, trustBadge } from "../ui";

const roleRu: Record<string, string> = {
  developer: "разрабатывает",
  deployer: "внедряет",
  researcher: "исследует",
  funder: "финансирует",
  standard: "стандартизирует",
  // Организация названа прямо в источнике позиции. Роль честно отличается от найденных
  // вторым поиском реализаторов: это упоминание, а не проверенное внедрение.
  mentioned: "названа в источнике",
};

function yearsWord(n?: number | null) {
  if (n == null) return "";
  const n10 = n % 10;
  const n100 = n % 100;
  if (n10 === 1 && n100 !== 11) return "год";
  if (n10 >= 2 && n10 <= 4 && (n100 < 12 || n100 > 14)) return "года";
  return "лет";
}

const featureRows = [
  ["Рост доли", "главный предиктор раннего сигнала", (n: number) => n.toFixed(2)],
  ["Новизна", "max(0; 1 − возраст / 10)", (n: number) => n.toFixed(2)],
  ["Организации", "независимые аффилиации", (n: number) => String(n)],
  ["HHI", "концентрация, чем ниже — тем лучше", (n: number) => n.toFixed(2)],
  ["n_T", "работы в год решения", (n: number) => String(n)],
] as const;

export function TrendCard() {
  const { id = "" } = useParams();
  const trend = trendById(id);
  const { query } = useApp();

  if (!trend) {
    return (
      <section className="empty card">
        <h3>Тема не найдена</h3>
        <Button to="/trends">К выдаче</Button>
      </section>
    );
  }

  const problem = trend.claims.find((item) => item.label === "Проблема");
  const advantage = trend.claims.find((item) => item.label === "Преимущество");
  const usecase = trend.claims.find((item) => item.label === "Кейс");
  const values = [
    trend.features.shareGrowth,
    trend.features.novelty,
    trend.features.orgs,
    trend.features.hhi,
    trend.features.nT,
  ];

  return (
    <article className="report">
      <p className="tiny">
        <Link to="/trends">Выдача</Link> · отчёт по сигналу
      </p>
      <header className="report-head">
        <p className="tiny">Запрос: «{query}»</p>
        <h1 style={{ marginTop: 8 }}>{trend.name}</h1>
        <p className="muted" style={{ marginTop: 12 }}>
          {trend.definition}
        </p>
        <div className="badge-row" style={{ marginTop: 16 }}>
          {trustBadge(trendTrust(trend))}
        </div>
      </header>

      {trend.assessment?.function_match && <section className="report-block">
        <h3>Соответствие назначению</h3>
        <p>{({yes: 'Связь подтверждена цитатой', no: 'Назначение отличается', uncertain: 'Связь требует проверки'} as Record<string,string>)[trend.assessment.function_match]}.</p>
        <p>{trend.assessment.function_reason}</p>
        {trend.assessment.function_quote && <blockquote>{trend.assessment.function_quote}</blockquote>}
        {trend.assessment.scope_note && <p>{trend.assessment.scope_note}</p>}
        {trend.assessment.scope_confirmation?.relation === 'enabling' && <p>Смежная обеспечивающая технология: сохранена для отдельного разбора.</p>}
        <p className="tiny">Автоматическая проверка. При разногласии моделей карточка остаётся спорной.</p>
      </section>}

      {trend.assessment?.early_evidence && <section className="report-block">
        <h3>Что изменилось относительно прежнего подхода</h3>
        <p>{trend.assessment.early_evidence.status === 'supported' ? 'В цитатах есть прежний подход, изменение и результат.' : 'Новое отличие пока не подтверждено тремя связанными фактами.'}</p>
        <p>{trend.assessment.early_evidence.reason}</p>
        {Object.entries(trend.assessment.early_evidence.proofs ?? {}).map(([key, proof]) => <div key={key}>
          <strong>{({baseline:'Что было раньше',change:'Что изменили',result:'Какой результат показали'} as Record<string,string>)[key] ?? key}</strong>
          <blockquote>{proof.quote}</blockquote>
        </div>)}
        <p className="tiny">Это проверка утверждения авторов. Она не доказывает мировую новизну или раннюю рыночную стадию.</p>
        {!trend.assessment.early_proof_enforced && <p className="tiny">Проверка экспериментальная: её результат пока не меняет порядок и оценку стадии.</p>}
      </section>}

      {trend.sourceSupport && <section className="report-block">
        <h3>Материалы и перепечатки</h3>
        <p>Проверенных документов: {trend.sourceSupport.verified_documents ?? 0}. Групп различающихся материалов: {trend.sourceSupport.content_groups ?? 0}.</p>
        <p className="tiny">Копии одного текста объединены. Разные домены не доказывают независимость владельцев и первичных исследований.</p>
      </section>}

      {trend.agentReview?.status && <section className="report-block">
        <h3>Проверка агентами</h3>
        <p>Qwen, Alice и DeepSeek отдельно проверяют одинаковые данные. Это автоматические оценки; модели могут ошибаться одинаково.</p>
        <p>Цитат, найденных в сохранённых документах: {trend.agentReview.verified_source_quotes ?? 0}.</p>
        {Object.entries(trend.agentReview.checks ?? {}).map(([role, check]) => <div key={role} style={{marginTop: 12}}>
          <strong>{({evidence: 'Доказательства', relevance: 'Тема и ранняя стадия', critic: 'Критическая проверка'} as Record<string, string>)[role] ?? role}</strong>
          <p>{({pass: 'Пройдено', fail: 'Есть возражение', unknown: 'Недостаточно данных'} as Record<string, string>)[check.verdict] ?? check.verdict}: {check.reason}</p>
          {check.quote && <blockquote>{check.quote}</blockquote>}
        </div>)}
        <p>Порядок выдачи: {trend.ranking?.method === 'LightGBM' ? 'модель LightGBM' : 'текущие правила; обученная модель ещё не подключена'}.</p>
      </section>}

      <section className="report-block">
        <h3>
          Баллы окна зрелости: {trend.signal} из {trend.scoreMax ?? 11}
        </h3>
        <p className="tiny">
          Это сумма проверяемых признаков, а не вероятность и не процент. Границы выведены
          из распределения эталонных категорий: медиана упоминаний 3, p90 = 423, медианная
          доля свежих работ 47 %. Каждый признак перечислен ниже.
        </p>
        <p style={{ marginTop: 12 }}>
          Такая цифра потому что доля ещё мала, рост устойчивый, возраст{" "}
          {trend.features.age ?? "н/д"} {yearsWord(trend.features.age ?? undefined)}, организаций{" "}
          {trend.features.orgs}, обзорной зрелости нет.
        </p>
        <div style={{ marginTop: 16 }}>
          <Sparkline values={trend.series} />
        </div>
        <p className="tiny" style={{ marginTop: 8 }}>
          Первое найденное упоминание: {trend.firstYear}. Ряд по полным годам.
        </p>
      </section>

      <section className="report-block">
        <h3>Описание технологии</h3>
        <p>{trend.definition}</p>
        {problem && <p style={{ marginTop: 12 }}>{problem.text}</p>}
      </section>

      <section className="report-block">
        <h3>Потенциальное преимущество</h3>
        <p>{advantage?.text}</p>
        {advantage && <div style={{ marginTop: 8 }}>{statusBadge(advantage.status)}</div>}
      </section>

      {/* Заказчик требует кейс-пример по каждой позиции. Отдельного утверждения «Кейс»
          извлекатель формирует не всегда — на замере 28.09 его не было ни на одной из
          пятнадцати карточек, и блок выводился пустым. Кейс здесь и есть дословная
          цитата источника: она показывает, кто и что уже сделал. Плюс найденные
          компании, если второй поиск их нашёл. */}
      <section className="report-block">
        <h3>Кейс-пример</h3>
        {usecase ? (
          <>
            <p>{usecase.text}</p>
            <div style={{ marginTop: 8 }}>{statusBadge(usecase.status)}</div>
          </>
        ) : trend.sources.length > 0 ? (
          <>
            <blockquote style={{ margin: 0, paddingLeft: 12, borderLeft: "3px solid var(--line)" }}>
              «{trend.sources[0].quote}»
            </blockquote>
            <p className="tiny" style={{ marginTop: 8 }}>
              Дословно из источника{" "}
              <a href={trend.sources[0].url} target="_blank" rel="noreferrer">
                {trend.sources[0].title}
              </a>
              {trend.players && trend.players.length > 0
                ? `. Реализуют: ${trend.players.slice(0, 3).map((p) => p.name).join(", ")}.`
                : "."}
            </p>
          </>
        ) : (
          <p className="tiny">Кейс не выделен: у позиции нет проверенной цитаты.</p>
        )}
      </section>

      <section className="report-block">
        <h3>Почему это слабый сигнал</h3>
        <ul className="predictors" style={{ marginTop: 0 }}>
          {trend.reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
        <table className="compare-table" style={{ marginTop: 16 }}>
          <tbody>
            {featureRows.map((row, index) => (
              <tr key={row[0]}>
                <td>
                  <strong>{row[0]}</strong>
                  <div className="tiny">{row[1]}</div>
                </td>
                <td>{row[2](values[index])}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      {/* Эксперт заказчика голосует по каждой позиции и первым спрашивает «кто это делает»:
          в его таблице к каждой строке приложены три-четыре компании. Игроки найдены
          отдельным поиском по каноническому термину, а не взяты из первой статьи, поэтому
          это независимое подтверждение, а не пересказ одного источника. */}
      {trend.players && trend.players.length > 0 && (
        <section className="report-block">
          <h3>Кто это делает ({trend.players.length})</h3>
          <table className="compare-table">
            <tbody>
              {trend.players.map((player) => (
                <tr key={player.name + player.url}>
                  <td>
                    <strong>{player.name}</strong>
                    <div className="tiny">{roleRu[player.role] ?? player.role}</div>
                  </td>
                  <td>
                    <div>{player.what}</div>
                    <div className="tiny" style={{ marginTop: 6 }}>
                      «{player.quote}»
                    </div>
                    <a className="tiny" href={player.url} target="_blank" rel="noreferrer">
                      источник
                    </a>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {/* Хроника и сделки. Эксперт заказчика отказывал позициям именно за пустоту этих
          полей: без даты он не отличает событие 2026 года от истории 2016-го, а без раунда
          со суммой и ведущим инвестором не видит, что категория формируется сейчас. */}
      {((trend.chronology && trend.chronology.length > 0) ||
        (trend.rounds && trend.rounds.length > 0)) && (
        <section className="report-block">
          <h3>Хроника и сделки</h3>
          {trend.rounds && trend.rounds.length > 0 && (
            <table className="compare-table">
              <tbody>
                {trend.rounds.map((r) => (
                  <tr key={r.org + r.date + r.amount}>
                    <td>
                      <strong>{r.org}</strong>
                      <div className="tiny">
                        {[r.stage, r.date].filter(Boolean).join(" · ") || "дата не указана"}
                      </div>
                    </td>
                    <td>
                      <div>
                        {r.amount}
                        {r.lead ? `, ведущий инвестор ${r.lead}` : ""}
                      </div>
                      <div className="tiny" style={{ marginTop: 6 }}>«{r.quote}»</div>
                      <a className="tiny" href={r.url} target="_blank" rel="noreferrer">
                        источник
                      </a>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {trend.chronology && trend.chronology.length > 0 && (
            <ul className="predictors" style={{ marginTop: 16 }}>
              {trend.chronology.map((e) => (
                <li key={e.date + e.org + e.what}>
                  <strong>{e.date}</strong> — {e.org}: {e.what}
                  <div className="tiny" style={{ marginTop: 4 }}>
                    «{e.quote}»{" "}
                    <a href={e.url} target="_blank" rel="noreferrer">
                      источник
                    </a>
                  </div>
                </li>
              ))}
            </ul>
          )}
          {trend.independentDomains && (
            <p className="tiny" style={{ marginTop: 12 }}>
              Независимых доменов в доказательствах: {trend.independentDomains.length}
              {trend.independentDomains.length < 2
                ? " — подтверждения со второго источника нет, позиция требует проверки."
                : `: ${trend.independentDomains.join(", ")}.`}
            </p>
          )}
        </section>
      )}

      <section className="report-block">
        <h3>Источники</h3>
        <table className="compare-table">
          <thead>
            <tr>
              <th>Название</th>
              <th>Дата</th>
              <th>Тип</th>
              <th>Язык</th>
              <th>Доверие</th>
            </tr>
          </thead>
          <tbody>
            {uniqueSources(trend).map((source) => (
              <tr key={source.id}>
                <td>
                  <a href={source.url} target="_blank" rel="noreferrer">
                    {source.title}
                  </a>
                  <p className="tiny" style={{ marginTop: 8 }}>
                    {source.summaryRu}
                    {source.generated ? " · сгенерированное резюме" : ""}
                  </p>
                </td>
                <td>{source.date}</td>
                <td>{source.type}</td>
                <td className="lang">{source.language}</td>
                <td>{source.trust}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      {trend.claims
        .filter((claim) => claim.status === "supported")
        .map((claim) => {
          const source = sourceById(trend, claim.sourceId);
          if (!source) return null;
          return (
            <section className="report-block" key={claim.label}>
              <h5>{claim.label}: цитата</h5>
              <div className="quote">
                <p>«{source.quote}»</p>
                <p className="tiny" style={{ marginTop: 8 }}>
                  {source.language === "en" ? "Язык оригинала: en" : "Язык оригинала: ru"} ·{" "}
                  <a href={source.url} target="_blank" rel="noreferrer">
                    первоисточник
                  </a>
                </p>
              </div>
            </section>
          );
        })}
    </article>
  );
}

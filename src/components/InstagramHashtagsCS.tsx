import { useMemo } from "react";
import type { InstagramPostInsight } from "@/hooks/useInstagramInsights";
import "@/styles/csInstagramHashtagsV15.css";

type Props = {
  posts: InstagramPostInsight[];
  account: string;
};

export default function InstagramHashtagsCS({ posts, account }: Props) {
  const { ranking, postsWithTags } = useMemo(() => {
    const counts = new Map<string, number>();
    let withTags = 0;

    for (const post of posts) {
      if (account !== "all" && post.username !== account) continue;

      const tags = new Set(
        (post.caption ?? "")
          .match(/#[\p{L}\p{M}\p{N}_]+/gu)
          ?.map(tag => tag.toLocaleLowerCase("pt-BR")) ?? []
      );

      if (!tags.size) continue;
      withTags += 1;

      for (const tag of tags) {
        counts.set(tag, (counts.get(tag) ?? 0) + 1);
      }
    }

    const ranking = [...counts.entries()]
      .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], "pt-BR"));

    return { ranking, postsWithTags: withTags };
  }, [posts, account]);

  return (
    <section
      className="cs-ig26__panel cs-ig26__hashtags-v15"
      aria-label="Hashtags mais usadas"
    >
      <div className="cs-ig26__hashtags-head-v15">
        <div>
          <h2>HASHTAGS MAIS USADAS</h2>
          <p>Frequência por publicação no período e conta selecionados.</p>
        </div>
        <span>
          {postsWithTags} {postsWithTags === 1
            ? "post com hashtag"
            : "posts com hashtags"}
        </span>
      </div>

      {ranking.length ? (
        <ul className="cs-ig26__hashtags-list-v15">
          {ranking.map(([tag, count], index) => (
            <li
              key={tag}
              className={index < 2
                ? "cs-ig26__hashtags-leader-v15"
                : ""}
            >
              <span>{tag}</span>
              <strong>×{count}</strong>
            </li>
          ))}
        </ul>
      ) : (
        <p className="cs-ig26__hashtags-empty-v15">
          Nenhuma hashtag encontrada neste período.
        </p>
      )}
    </section>
  );
}

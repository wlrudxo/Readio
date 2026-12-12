# AI Labeling Workflow

This is the source of truth for AI speaker labeling. If older chat, memory, or examples conflict, follow this document.

## Outcome and success criteria

For the requested book, range, or chapter:

- assign exactly one allowed `speaker_key` to every target text segment;
- write labels only through the validated CLI;
- leave no missing target labels;
- preserve novel-specific facts needed by later batches without storing derived progress by hand.

The labeling result is a sparse label spec: one line per speaker listing segment numbers and inclusive ranges. `#` starts a comment.

```text
speaker_a 1659 1661 1697-1699
speaker_b 1969
```

With `--default narrator`, every unlisted, still-unlabeled segment in the applied range becomes `narrator`, so only other speakers (and the quote lines you decide are narration; default loop step 7) need to be written. A JSON array of `{"segment_no", "speaker"}` objects is also accepted.

## Runtime and data safety

Run backend commands from the repository root with the Windows virtualenv:

```bat
cmd.exe /c backend\.venv\Scripts\python.exe backend\scripts\novel_text_cli.py "BOOK_ID" COMMAND
```

From Git Bash, `backend/.venv/Scripts/python.exe backend/scripts/novel_text_cli.py "BOOK_ID" COMMAND` is equivalent. `list-books` prints `id<TAB>title` per book. `BOOK_ID` may be any unique part of a book's id or title (compared after NFKC normalization, so `x` matches `ｘ`); the resolved id is printed to stderr. Output can exceed a tool's display limit; redirect it to a file and read the file in parts when needed.

Do not edit these generated artifacts directly:

```text
projects/<book_id>/source/document_model.json.gz
projects/<book_id>/segments/segments.jsonl.gz
projects/<book_id>/segments/segment_overrides.json
projects/<book_id>/segments/speaker_labels.tsv
```

All labeling coordinates are current document-v2 text `segment_no` values. If document-v2 is missing or stale, repair/bootstrap that contract first. After segmentization or splitting, discard any unapplied old-coordinate output and reread.

## Default loop

1. Read the chapter list with per-chapter missing counts, and data-derived progress with contract warnings:

   ```bat
   ... "BOOK_ID" chapters
   ... "BOOK_ID" labels status
   ```

2. Resolve contract warnings that affect the work. Do not delete orphaned labels automatically; investigate their segmentization history. Before the first batch of a book, set it up: a new cast must contain `narrator`, `extra_female`, and `extra_male` (Character cast); run `ruby kana-size` and register gaiji images (Pronunciation pass).
3. Read the next missing segments:

   ```bat
   ... "BOOK_ID" labels read
   ... "BOOK_ID" labels read --chapter 4
   ... "BOOK_ID" labels read --start 121 --end 290 --next 300
   ```

   `labels read` selects the next `--next` (default 150) missing segments, stays inside the first missing segment's chapter unless `--cross-chapters` is given (use it for books of many short chapters), and extends the window so it never stops inside an open quote. `--start N --end M` reads every missing segment of that range across chapters; `--next` caps it, and a capped view ends with `# truncated at N`. A bounded read stops at `M` even inside an open quote, so end it at a scene break or chapter end. `--start N` alone reads the next missing segments from `N` on, e.g. past a deferred segment. `--chapter` takes the index printed by `chapters`. For long windows, `--out FILE` writes the view to a UTF-8 file and prints a one-line summary; read the file in parts. When turn-taking crosses a window boundary, read the following window before deciding those labels.
4. Split first: collect every segment of the window that needs a split (check each `!mixed?` line and any unbracketed speech; see Mixed-speaker segments), split them all in one `segments split --splits-file` call, and reread the window with the same `--start` before labeling. Then infer speakers for the `## target` lines only, using the evidence and rules below and only the listed speakers. Inspect ruby markers alongside the text, following the pronunciation pass below.
5. If a named recurring speaker is missing, add that speaker before applying.
6. Write the spec to a `labels_<start>_<end>.tmp` file in the repository root (`*.tmp` is git-ignored; give every temp file, including split files, a prefix unique to your run and delete only those when the run is finished, because other runs may share the root) and apply it with the read range as bounds (or a prefix of it that ends at a scene break; the unapplied tail is reread next time):

   ```bat
   ... "BOOK_ID" labels apply --start 2419 --end 2569 --default narrator --file labels_2419_2569.tmp
   ```

   A short spec can be passed inline instead of a file, with `;` between lines: `--spec "speaker_c 1457-1465; narrator 1466"`. Ranges skip scene breaks. An unlisted, unlabeled continuation `^N` takes the speaker you listed for its opener `N` (`inherited_count`), so list only the opener of a multi-segment speech; list a continuation only when its speaker really differs. An unlisted opener and its continuations take the default. For a range whose narration key changes by section (a viewpoint change, third- and first-person sections in one chapter), use `--default-map "2419-2480=narrator,2481-2569=narrator_speaker_a"` instead of `--default`.

   Apply validates every label and refuses the write while `quote_mismatches` remain: quote continuations whose speaker differs from the segment that opened the quote. Fix the labels, or pass `--skip-quote-check` only when the speaker really changes inside the open quote (including a reveal line inside an open quote, where the key changes from that line on). The applied result always carries `quote_mismatches` (empty after a clean apply). Add `--dry-run` to see the same result without writing when you are unsure of a spec.
7. Review the two lists in the result. `default_quote_lines` are lines starting with 「, 『, 〈, or 〝 that a default filled. List every such line you decided explicitly, including the ones you decide are narration (a sign, a nickname, an imagined line: list them with the narration key), so this list shows only lines you never considered; a forgotten speaker shows up here. `narration_quote_lines` are the other such lines that got `narrator` or `narrator_*` by your spec or inheritance; skim them for a slip. Relabel a mistake with a corrected spec (see Correcting applied labels).
8. Confirm `range_complete` in the apply result, then repeat from step 3. For the final requested range, verify explicitly:

   ```bat
   ... "BOOK_ID" labels missing --start 121 --end 290
   ```

   Without `--start/--end`, `labels missing` checks the whole book.

Completion means `missing_count` is `0`. `last_labeled_segment_no` is not proof of contiguous completion; `labeled_through_segment_no` and `first_missing_segment_no` are derived from current data and are authoritative.

## Reading view and evidence budget

`labels read` prints plain text. `#` header lines carry the book title, ruby on/off, the speakers as `key(name)`, `ai_context` lines, and the target segment numbers. Each segment is one line:

```text
1697 「朝です。
1698 ^1697 窓を開けましょう。」
2091 [narrator] 資料館へ歩いた。 {資料館=しりょうかん}
    tts: …
```

- Gaps in the `# target` numbers are scene breaks, not missing work.
- `[speaker]` is an existing label (context lines, or every line with `--all`).
- `^N` marks a segment that continues the quote opened at segment `N` (a line opening 「, or 『/〈 outside an open quote, without closing it); it normally has the same speaker as `N`.
- `!mixed?` marks a segment that holds a whole 「」 sentence, or a 『』 with a comma or sentence punctuation inside, and narration outside it; check whether it needs a split (see Mixed-speaker segments). A short 『』 speech without punctuation and unbracketed speech are never flagged; find them yourself.
- `{base=reading}` is an explicit EPUB pronunciation ruby, `{base?reading(kind)}` is unsupported or unclassified ruby, and `!code:base?reading` is a ruby warning on that segment. `〓` in a base is a gaiji image the text cannot show (`{〓島=さめじま}`, `{〓=しか}`); the reading reaches TTS. Emphasis dots and identical ruby are omitted.
- A `tts:` line appears when this book's rules or a text override change what TTS reads beyond ruby and global rules; `--tts` shows it wherever TTS text differs from the source, and `--no-tts` omits it. Once the book's name readings are settled, add `--no-tts` to later reads: every narration line that contains a ruled name would otherwise carry a `tts:` line. `[skip_tts]` marks suppressed speech. The segment text remains the canonical text for attribution.

The default context windows are 10 segments on each side. Increase `--context-before` or `--context-after` only when attribution remains ambiguous. Use `--include-voice-notes` only for voice/persona matching. Add `--brief` to later reads in the same session to omit the speaker, context, and legend header. `--no-ruby-markers` drops the ruby markers and warnings once readings are settled. `labels read --start N --end M --all` shows a range with its current labels for review or wider dialogue context, and `labels get --start N --end M` prints existing labels in spec form (`labels get --counts` prints speaker counts instead, for the whole book without `--start/--end`, e.g. for the report). To check how an earlier line of the same kind was labeled, use `labels search --pattern REGEX` (optionally `--speaker KEY`, `--start` and/or `--end`, `--limit`, and `--width N` to cut long lines around the match).

Extra reads are justified when a recurring speaker is absent, evidence conflicts, a wider dialogue window is needed, or the user asks for voice matching. Do not repeat reads already covered. If evidence is still insufficient, leave only the uncertain segment out of the applied range, state the ambiguity, and continue with confident segments.

## Pronunciation pass during labeling

Read ruby markers while labeling, and keep pronunciation changes separate from the label spec. Do not change the saved ruby on/off preference without the user's instruction, and do not synthesize or replace audio as part of labeling unless requested. A text inspection can identify risks, but cannot prove how the model will pronounce a string.

### Source readings (ruby)

- A `{base=reading}` marker is explicit EPUB pronunciation evidence. Emphasis dots, identical text, unclassified ruby, and structural warnings are not automatically usable pronunciation.
- With ruby enabled, valid source readings already reach TTS. Do not duplicate them as rules unless the same name also appears without ruby. With ruby off (the header shows `ruby off`; the default is on), no EPUB reading reaches TTS: treat every occurrence as unrubied and use the explicit readings as evidence for literal rules.
- Investigate warnings and unsupported readings using the local source context. If evidence remains ambiguous, report the candidate instead of saving a guessed reading. A correction entry does not make an unsupported annotation pronounceable.
- If a valid ruby reading itself needs a justified correction, use an exact `(base, reading_raw) -> reading` ruby correction: `ruby correct --base B --raw R --reading X` (repeat the three for several; `ruby uncorrect --base B --raw R` removes one). Ordinary TTS replacement rules deliberately cannot overwrite protected ruby spans. Do not modernize unusual spellings merely because they look unfamiliar.
- 並字ルビ: many EPUBs write ruby without small kana (`じろう` for じろう), which TTS would read as written. At book setup, `ruby kana-size` writes small-kana corrections for such a book from UniDic: only kana size changes, and only where the dictionary reading matches the ruby otherwise (`器用=きよう` stays). It lists the `unresolved` pairs; `tts-rules list` shows the correction count as `ruby.kana_size`. When a target line shows an unresolved pair whose small kana is plain from the word (`朝=ちよう` → `ちょう`), fix it with `ruby correct`; a manual `--reading` equal to `--raw` cancels a generated correction. Leave names and glosses you cannot verify.

### Book literal rules

- For unusual character/place names and other proper nouns that are likely to be misread, use explicit EPUB readings or an already established reading in this book, and add a book-scoped literal TTS replacement for occurrences without ruby when the mapping is unambiguous. Spell it as it is pronounced, with small kana (`次郎` → `じろう`). Do not guess a name's reading or propagate a context-specific literary gloss to every occurrence of an ordinary word.
- When a short name collides with ordinary words (e.g. `真` in `真剣`), add only context-bound patterns such as `真ちゃん` and report the bare name as an unresolved candidate. When the name is only ambiguous inside a longer name (`翠` in `翡翠`), a `--regex` rule with a lookaround such as `(?<!翡)翠` is acceptable once the preview shows no other collision; use `--regex` only when a literal pattern cannot avoid a collision.
- Preview, then add. Both apply the book's saved ruby setting, so ruby-protected occurrences show as unchanged:

  ```bat
  ... "BOOK_ID" tts-rules list
  ... "BOOK_ID" tts-rules preview --pattern 資料館 --replace しりょうかん
  ... "BOOK_ID" tts-rules add --pattern 資料館 --replace しりょうかん
  ```

  The preview reports every ruby reading of the pattern in the book, the occurrence count, unchanged (ruby-protected) segments, and before/after samples; check it for same-spelling collisions and avoid broad replacements. Repeat `--pattern`/`--replace` pairs for several names in one call; `add` previews all of them first, saves nothing if any pattern already has a rule, and preserves all other rules. `tts-rules update --pattern P --replace R` changes an existing book rule and `tts-rules remove --pattern P` deletes one, with the same preview-first behavior; both take a regex rule's pattern text as is, without `--regex`. `--summary` prints one compact line per pattern (use it for multi-pattern calls), `--samples N` sets the number of samples, and `--until N` counts and samples only segments up to `N`; pass your current read end so samples show no later text.
- Literal rules apply longest pattern first (a book rule before a global one of the same length), so `青木次郎` wins over `青木` without extra care. Global rules are edited in the app (or the `/books/{book_id}/tts-rules/combined` endpoint), not during labeling.

### Gaiji images

A gaiji image with empty alt text (a character outside JIS such as 𠮟, a symbol, a formula) is not part of the text; the reading view shows it as `〓` in the line, or `⟨text⟩` once registered. A gaiji inside ruby needs nothing: its reading reaches TTS (`{〓島=さめじま}`). Register the others at book setup:

```bat
... "BOOK_ID" gaiji list --extract gaiji_img_tmp
... "BOOK_ID" gaiji set --src images/00001.jpeg --text 叱
```

`gaiji list` prints each image path, its registered text (`-` if none), its segments, a sample line, and with `--extract DIR` a copy of the image file (use your temp prefix for `DIR` and delete it afterwards). Look at the image, and register the text it shows when it is clear from the image and its uses (repeat `--src`/`--text` pairs). One entry covers every use of that image in the book; TTS reads the text, and book rules can match it (`鮫島` → `さめじま` after `鮫` is registered). Leave logos, decorations, and pictures unregistered, and leave a formula unregistered unless its spoken form is plain. `gaiji remove --src` undoes an entry. The segment text itself does not change.

### Reporting

Report added or corrected readings with their source segment numbers, the `ruby kana-size` count and the pairs you corrected, registered and unregistered gaiji images, and unresolved candidates. Report suspected source defects (likely typos and dropped characters) in a separate list with segment numbers; do not patch them with TTS rules.

## Speaker decisions

In this section, *the narration key* is `narrator_<character key>` in a first-person section and `narrator` otherwise; `narrator` always means that literal key.

Narration and quotes:

- Narration, action/sound description, inner narration, rules, signs, notices, and ordinary document or written text use the narration key.
- Quotation marks do not by themselves imply speech. Use a character only for words actually spoken by that character. A remark re-quoted inside a narration sentence (`さっき兄が「もう帰る」と言っていた。`) stays in that segment with the narration key; do not split it. A 「」 line standing alone that replays words a character actually said earlier (a recalled phone call, a flashback line) uses that character.
- Imagined, hypothetical, anticipated, or figurative lines that nobody says aloud in the scene use the narration key: a pictured greeting, `「助けて」` followed by `と叫ぶに違いない。`, 「…」と言わんばかり, a face that "says" 「しまった」.
- Unbracketed speech (often after `──`): words a character says aloud in the scene use that character when they form their own sentence; when a narration sentence carries them (a と/って tag, 〜と言われた, reported speech), the whole sentence is narration. Split unbracketed speech only at sentence boundaries, never inside a sentence. The segmenter already separates a bracketed quote from its tag (`「あっ」` → the speaker, `と声を上げた。` → narration).
  - `待ってよ。慌てて妹が追いかけてきた。` → split: `待ってよ。` the sister, `慌てて妹が追いかけてきた。` narration.
  - `もう行くと言って兄は席を立った。` and `あっ、と誰かが声を上げた。` → one narration segment.
  - A recalled scene rendered as it was said, or an instruction quoted as it was spoken, uses the speaker; remembered gist, a paraphrase, a lesson or maxim the narration sums up, and echoed or imagined words use the narration key. Apply the same test to every occurrence of a recurring line, so one repeated admonition is not split between the speaker and the narration key.
  - In first-person narration, the narrator's own unbracketed words inside a narration segment keep the narration key; do not split them off.
- A line of only `──`, `……`, or similar is a silent turn of the character whose turn it is when it is bracketed (`「……」`), and the narration key when it is not.
- A directly attributed quotation inside a document, article, broadcast, or message may use the named character when it clearly represents that character's own words; surrounding reporting keeps the narration key.
- Words a speaker quotes inside their own spoken line (another person's remark, a letter, a note) belong to that speaker, because that speaker is the one saying them aloud. This includes continuation segments that carry the quoted part.
- In a diary, log, or summary written in narration, 「」 lines that report what someone actually said in the recounted scene use that speaker; paraphrase, reported gist, and the writer's own entries use the narration key.
- Text presented as narration that the story later reveals was a character reading aloud (a speech, a slide presentation, a letter read out) keeps the narration key up to the reveal, so the voice does not spoil it; lines after the reveal use the character.

Voices, media, and scenes:

- A voice actually heard in the scene through a radio, TV news, in-flight or station announcement, loudspeaker, or recording uses `extra_*` when the speaker is unnamed, and the character's key when a known character is the one speaking or reading it. A machine voice (a device's synthesized speech, an automated intercom, a talking vending machine) likewise uses `extra_female` or `extra_male` by how the text presents it, or its own key when it is a character in its own right. This differs from in-story fiction below: an announcer is a real speaker in the story world.
- Characters that exist only inside in-story media or nested fiction (a manga, game, TV show, or book within the book) use the narration key, not a cast or `extra_*` key. Only real in-scene speakers get character keys. When the book's main narrative is itself a story within the story (a manuscript inside a frame, a tale a character tells that the book renders as its own sections), that narrative is the story body: its narration and dialogue follow the normal rules, and only excerpts nested inside it are in-story media.
- A script or play printed as text inside the book (lines of `役名　台詞` without 「」) is in-story fiction that the reader reads, so it uses the narration key; lines a character actually performs aloud in the scene use that character.
- Text laid out as a figure rather than prose (one character or symbol per line, a cipher grid, a floor plan drawn in characters) keeps the narration key. Do not change its TTS; list those segment numbers in the report as `skip_tts` candidates for the user.
- Dialogue inside a flashback, a recollection, or a dream rendered as a scene uses the character who says it (a dream figure: the dreamed character's key, or `extra_*`). A later recollection of dream speech follows the replay test above. A daydream or supposition in the narration is imagined, not a dream scene. The flashback's narration follows the section rule: a third-person flashback of events the first-person narrator did not witness uses `narrator`.
- A first-person account a character gives aloud in the scene (testimony, a confession, a statement to the police) uses that character's own key, not a narration key.

First-person narration:

- First-person narration is voiced by its viewpoint character. Label it `narrator_<character key>` (e.g. `narrator_speaker_a`, name `<character name> (지문)`), and label that character's spoken lines with the character key itself; add both keys to the cast if missing. Everything the first-person narrator relates, including signs, documents, and letters quoted in the narration, uses the narration key. `narrator` remains for third-person narration and for book structure outside the story voice: front matter, chapter titles, section numbers (`１`, `２`, …), end marks such as `（了）`, and paratext. In a book narrated in the first person throughout, list those structure lines as `narrator` in the spec (`labels search --pattern "^[０-９0-9]+$"` finds bare section numbers). Keeping narration and speech apart lets them share one voice or use different ones later.
- A narrator whose name merely appears late is not hidden (e.g. a 僕 whom classmates first call by name in chapter 2): use `narrator_<key>` from the first line. If the name has not appeared yet, pick a descriptive key pair (`narrator_protagonist`/`protagonist`, names `主人公 (지문)`/`主人公`) and `characters rename` both when the name appears; keys never change.
- Only when the story deliberately hides who narrates (the identity is a twist the text withholds, e.g. an unnamed 私 whom the last chapter reveals as the culprit) does that narration use `narrator` up to the reveal, so a long passage is not read in an unfamiliar mystery voice; from the revealing line on it uses `narrator_<character key>`. Do not relabel the narration before the reveal. The hidden narrator's spoken lines follow the `mystery_voice` rule below.
- When the viewpoint changes between chapters or sections, each first-person section uses its own viewpoint character's narration key and third-person sections use `narrator`; apply them with `--default` per section or one `--default-map`. Record which character narrates which chapter in the context memory.

Who speaks:

- For unattributed consecutive dialogue, follow the order of characters established by the nearest narration and ongoing turn-taking. Simultaneous speech uses the first named participant. Do not turn clearly spoken lines into narration merely because attribution is implicit.
- When the speaker is one of a known set (twins, a pair) and the text never says which: if they would be voiced alike, give them one shared key (name e.g. `双子`); otherwise pick one rule (e.g. the one named first in the scene speaks first, then they alternate), record it in the context memory, and apply it throughout the book.
- For an unspecified crowd or group, use judgment; the narration key is acceptable.
- Use `extra_female` or `extra_male` for unnamed or one-off minor speakers (cast names `엑스트라(여)` and `엑스트라(남)`). Give a meaningful recurring role a stable dedicated key, even when the story withholds the name (describe it in `name`, e.g. `老女`). A named character who matters to the plot (a victim, a suspect) gets a dedicated key even if they speak in only one scene; a named side character with only a few incidental lines (a pupil, a clerk) may stay `extra_*` by gender, including children. When the text never states the gender, choose from the role and context and mention it in the report, unless the gender may be part of a twist (see Character cast).
- Several similar named minor speakers (numbered soldiers, a squad, a set of playing cards): give individual keys only to those with a substantial number of lines, and let the rest share one group key, so the cast does not fill with keys that each need a voice.
- A character first shown only by description (an eye-patched girl who appears in several chapters) and named later keeps one key from the first line: use the real-name key when the story is not hiding who it is, as with a late-named narrator; when the withheld name is part of a twist, follow the next rule.
- A character in disguise or under an alias keeps their own key when the text lets the reader recognize them; when the story deliberately hides that they are the same person, label by the identity the story presents (the alias's own key, or the impersonated cast member's key) so the voice does not spoil the reveal; from the revealing line on (the first line that makes the true identity plain to the reader), use the real character's key. The two keys stay separate (the user can give them one voice later); never record their link where the user sees it (see Character cast).
- When a speaker's identity is unknown at that point in the story and the voice matters to the plot (a voice in the dark, an unseen caller, the culprit before the reveal), add a `mystery_voice` key (name `정체불명의 목소리`) to the cast if it is missing and use it, even if a later reveal makes the identity inferable; do not spoil the narrative through voice assignment. It is not for a voice whose source the text identifies at once or within a few lines (a recording, phone, or intercom voice that the narration or a reply names right away uses that character's key from its first line; a scream from an unseen stranger uses `extra_*`), nor for a speaker who is merely unnamed but not hidden.
- Label only the target range, apart from corrections to earlier labels (below). `--default` fills only the applied range; list every other speaker explicitly.

## Correcting applied labels

When a later window shows an earlier decision was wrong (a one-off speaker becomes recurring and gets a dedicated key, a misattributed line), relabel those segments with a spec that lists only them and no `--default`, e.g. `labels apply --start 1457 --end 1465 --spec "speaker_c 1457 1459 1461-1465"`. Only listed segments change; the others keep their labels. Already-labeled `^N` continuations do not inherit, so list them too (`labels get` prints the range in spec form to edit). A reveal is not a correction: labels before it stay as they are. Mention the correction in the batch report.

## Paratext

Author's notes, afterwords, postscripts, editor's notes, and commentary (作家の言葉, あとがき, 解説, etc.) are labeling targets like the story text, so every book is voiced end to end. Label them `narrator`, including any quotations they contain; `labels apply --default narrator` without `--file` labels a whole paratext range, and its `default_quote_lines` need no review. Judge by content, not by heading: an afterword, preface, or note that belongs to the fiction (a character's manuscript, a nested novel) is story text and follows the speaker decisions. If the book presents it as real paratext until a later reveal (an in-story novel printed as the afterword), it stays `narrator` up to the revealing line, and the reveal does not relabel it.

## Character cast

Add recurring characters with stable lowercase keys; repeat `--key`/`--name` pairs to add several at once:

```bat
... "BOOK_ID" characters add --key speaker_a --name "話者一"
... "BOOK_ID" characters add --key extra_female --name "엑스트라(여)" --key extra_male --name "엑스트라(남)"
```

Change display names with `characters rename --key KEY --name NAME` (repeatable pairs). When two characters share a display name, suffix the later one's `name` with ` (2)`. Cast names, context lines, and the report are shown to a user who has not read the book: a cast name is the character's name only (or a role description while the name is withheld), and none of them may hint at a hidden identity, an alias link, or a gender or age that may be part of a twist. `--ref-audio` is optional. Do not reuse another established character's reference voice unless the user explicitly requests it. For initial bulk setup, read the cast and replace it with validated JSON:

```bat
... "BOOK_ID" characters get
... "BOOK_ID" characters set --file cast.tmp
```

## Mixed-speaker segments

Split only when one text segment truly contains multiple speakers and no single label is correct—not merely to improve pacing. Where to split (and where a sentence stays whole) follows the unbracketed-speech rule in Speaker decisions. A `!mixed?` line whose 「」 holds words spoken in the scene splits at the brackets, like the segmenter's own quote/tag split (`彼は振り返り、「もう遅い。帰ろう」と言った。` → `彼は振り返り、` / `「もう遅い。帰ろう」` / `と言った。`); a re-quoted earlier remark or a quoted phrase stays whole.

1. Split before labeling the window that contains the segments (default loop step 4). A split found only after labeling is deferred: apply the confident labels around it (two applies when it lies mid-range), then split it.
2. Write every split of the window to one `--splits-file` holding a JSON array of `{"segment_no": N, "parts": [...]}`: the exact text parts in order, all numbered as they are before the call. Every split is checked first; if any is invalid, the command lists all errors and changes nothing. A single split can use `--segment-no N --parts-file FILE` with a JSON array of strings.

   ```bat
   ... "BOOK_ID" segments split --splits-file segment_splits.tmp --created-by ai --reason multiple_speakers_in_one_segment
   ```

   Progress goes to stderr. The JSON result is printed only after the new numbering is committed, so a read right after it already uses the new numbers. Wait for the command to finish; do not rerun a split whose result you have not seen.
3. Discard unapplied output based on the old ordering; never guess the new numbers. Each split's `relabel_range` gives its new parts, and `renumbering` lists runs of old numbers and their `shift` (old `N` in `old_start..old_end` is now `N + shift`).
4. Reread (the whole window when you split before labeling, otherwise each `relabel_range`), label, and verify the affected range again.

The backend records the override and remaps saved labels where possible.

## 『』 speech style

By default 『』 is treated as a title, term, or quoted phrase: it never starts its own segment, and a sentence containing it stays whole. A paragraph that consists only of a 『』 line is still its own segment and is labeled normally (for example a phone voice).

Some books write other speakers' spoken lines in 『』 inside a paragraph, such as `係員は声を落とし、『窓を閉めます』` or `『朝になりました』画面の中で係員が言う。`. With the default setting such a segment mixes speakers.

If the book has only a few such segments (search the book for them; up to about 40, or confined to one story of a collection), treat each as a mixed-speaker segment and split it with `segments split` as above; do not change the book setting. When the style recurs throughout the book:

1. Stop labeling at that point. Do not apply labels for the mixed segments or guess a single speaker for them.
2. Report the style to the user with several segment numbers and their text.
3. Only after the user approves, switch the book to split 『』 and rebuild:

   ```bat
   ... "BOOK_ID" segments settings --split-double-quotes on
   ... "BOOK_ID" segments rebuild --preview
   ... "BOOK_ID" segments rebuild
   ```

4. Segment numbers change; discard unapplied output, then continue from `labels status`. Labels of unchanged segments are preserved by `segment_uid`.

## Context memory

When asked for reader-facing character notes or a plot summary, write them in the configured data root at [`projects/<book_id>/notes.md`](docs/BOOK_NOTES_20261212.md) and preserve the reader's existing notes.

`metadata/ai_context.txt` is durable novel-specific memory, not a progress tracker or workflow document. Store only facts that materially help future attribution, such as a confirmed relationship, an alias the text makes plain, which character narrates which chapter, the rule chosen for indistinguishable speakers, a placeholder key awaiting a name, or a book-specific structural exception (a frame narrative, a 『』 speech habit). Context lines are user-visible, so the Character cast spoiler rule applies.

A long book may be handed to a fresh agent mid-run, or you may lose earlier context. Record each such fact as soon as it is settled and keep every recurring speaker in the cast with a clear name, so that this document, `labels status`, `characters get`, and `context get` are enough to continue. Spoiler facts are not stored; a successor recovers them from the text and existing labels (`labels search --speaker KEY`).

Never store:

- “labeled through” chapter/range/segment progress;
- CLI instructions, file contracts, or generic speaker rules;
- label-by-label history or personality/voice profiles.

Read it with `context get`. Append one fact with `context add --text "..."`; rewrite the whole file with `context set --file FILE` only when correcting or removing lines.

`labels status` is the only authority for progress. `labels read` drops legacy manual progress lines from its context header, and `labels status` reports them as contract warnings until the file is cleaned up.

## Final report

Report the applied count and range, speaker counts (`labels get --counts` for the whole book), final missing count, new cast keys, non-obvious decisions, splits, corrections, context changes, pronunciation changes and unresolved candidates (Pronunciation pass, Reporting), suspected source defects, and `skip_tts` candidates, following the Character cast spoiler rule. State explicitly whether ambiguities remain. For large batches, do not paste the entire label spec unless requested.

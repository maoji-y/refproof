# refproof

**在审稿人之前，揪出假的、错的、已撤稿的参考文献。**

[**在浏览器里直接用 →**](https://maoji-y.github.io/refproof/?demo) · [English](README.md)

AI 写作工具会编出格式完美、但根本不存在的文献；人手写 DOI 会打错，年份会记错，还会引用后来被撤稿的论文。
refproof 把参考文献表里的每一条拿到 **Crossref、arXiv、OpenAlex** 查一遍，和你写的内容逐项比对，
告诉你哪几条有问题；能找到正确文献时，直接给出正确的 DOI。

支持 **BibTeX、LaTeX、Word（.docx）、RIS 和直接粘贴的文本**（含 **GB/T 7714** 格式）。
不需要任何 API key；网页版不上传文件。

<p align="center"><img src="docs/screenshot.png" width="720" alt="refproof 截图"></p>

## 能查出什么

| 结果 | 含义 |
|---|---|
| ❌ 查无此文 | 任何数据库里都没有这个标题 + 作者的文献，典型的"编造文献" |
| ❌ DOI 错误 | DOI 存在，但指向另一篇论文；会给出正确的 DOI |
| ❌ DOI 不存在 | 这个 DOI 从未注册过 |
| ❌ 已撤稿 | 论文已被撤稿或撤回（Crossref + Retraction Watch 数据） |
| ⚠️ 信息不符 | 论文存在，但年份、第一作者或标题写错了 |
| ⚠️ 无法确认 | 书、报告、学位论文和部分中文文献常常没有收录，只能提示，不算错误 |
| ✅ 已核实 | 找到了，标题、第一作者、年份一致；预印本若已正式发表会提示 |

## 用法

**网页**：打开 [maoji-y.github.io/refproof](https://maoji-y.github.io/refproof/?demo)，拖入文件或粘贴参考文献表。

**命令行**：

```bash
pipx install git+https://github.com/maoji-y/refproof
refproof paper.bib            # BibTeX
refproof 论文.docx             # Word：优先读 Zotero / Mendeley / EndNote 域代码，否则读"参考文献"标题后的列表
refproof main.tex             # 只查 main.tex 里实际引用的条目
```

**GitHub Action**：每次提交自动检查，问题直接标注在 `.bib` 的对应行上。

```yaml
- uses: maoji-y/refproof@v0
  with:
    files: paper/references.bib
```

## 为什么不会乱报

搜索引擎总会返回"最像的一条"。只看第一条结果，编造的文献就会漏掉；要求完全一致，真文献又会被误报。refproof 的做法：

- 有 DOI：先解析 DOI，再核对标题。标题对不上就判为 DOI 错误，并按标题找回正确的 DOI。
- 没有 DOI：在 Crossref、arXiv、OpenAlex 按标题和整条引文检索。**标题、第一作者、年份都对上才算找到。**
- 同名论文（比如好几篇都叫 "Attention is all you need"）优先选作者对得上的；"Deep learning" 这类短标题必须作者也一致；"某某实验室"这类机构作者不参与比对。
- 书、报告、学位论文、网页，以及中日韩文献：查不到只记为"无法确认"，不报错。

在一篇风电综述的 320 条真实文献上测试（有 DOI 的 BibTeX、去掉 DOI 的 BibTeX、去掉 DOI 的粘贴文本），**没有一条真文献被误报为假、错或撤稿**。

## 局限

- 查不到是**证据，不是定论**，被标记的文献请自己再核一遍。
- 没有 DOI 的中文文献（如知网）覆盖有限，只会标为"无法确认"。
- 只检查"文献是否存在、是否引对"，不检查文献内容是否支持你引用它的那句话。

MIT 许可。

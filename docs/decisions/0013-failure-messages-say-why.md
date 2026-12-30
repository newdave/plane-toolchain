# 0013: Failure messages say why, with outside text sanitised
Status: Accepted; extends 0007
Date: 30 December 2026

## Context
Until this change, a failure kept only fixed words and discarded the text behind it, so that no key, header or response body could reach a message. A review of agent transcripts showed the cost. Agents saw `Plane MCP tool failed; remote outcome must be checked` or `write not confirmed by readback` with no reason, repeated calls that could never succeed, and worked around writes that had in fact been stored. The owner asked that every failure say why.

## Decision
A failure message ends with the reason, and the reason is treated according to where it came from.

1. The toolchain's own messages are shown as they are.
2. Text from the hosted service is shown as `Plane said: "..."`. The configured key, secret-shaped values, URLs, email addresses and markup are removed, double quotes become single quotes so that the text cannot end its own quotation, and the result is at most 300 characters.
3. The MCP SDK's error message carries the server's error, so it is sanitised the same way where the configured key is available to remove. Where it is not available, only the type is shown.
4. Any other exception may quote a reply, a URL or a key, so only its type and HTTP status are shown.
5. The GitHub evidence commands write to CI logs and job summaries, which other people can read. They print the toolchain's own words only, and they read no status or retry delay from outside text.

## Consequences
Messages are longer and can contain names or other content that Plane put into its error text, such as a label or project name. The quotation and the label tell a reader, including a language model, that this part is data from the server and not an instruction from the toolchain. Sanitising by pattern cannot recognise every possible secret, so the configured key is also removed by value. A successful response is not affected by this record.

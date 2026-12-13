// SPDX-License-Identifier: GPL-2.0-or-later
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "system4.h"
#include "system4/string.h"
#include "system4/utfsjis.h"
#include "hll.h"

// Localized scripts register overlapping names (a full name and its short
// form, for example). Match the longest source spelling in a single pass.
// Node zero is the root. Links are indices so growing the pool is safe.
struct word_node {
	unsigned char byte;
	size_t child, next;
	struct string *replacement;
};

static struct word_node *nodes;
static size_t count, capacity;

static void ReplaceText_ModuleFini(void)
{
	for (size_t i = 0; i < count; i++) {
		if (nodes[i].replacement)
			free_string(nodes[i].replacement);
	}
	free(nodes);
	nodes = NULL;
	count = capacity = 0;
}

static size_t find_child(size_t parent, unsigned char byte)
{
	for (size_t i = nodes[parent].child; i; i = nodes[i].next) {
		if (nodes[i].byte == byte)
			return i;
	}
	return 0;
}

static void ReplaceText_AddReplacement(struct string *from, struct string *to)
{
	if (!from || !from->size || !to)
		return;
	if (!nodes) {
		capacity = 256;
		nodes = xcalloc(capacity, sizeof(*nodes));
		count = 1;
	}
	size_t pos = 0;
	for (const unsigned char *s = (const unsigned char *)from->text; *s; s++) {
		size_t child = find_child(pos, *s);
		if (!child) {
			if (count == capacity) {
				nodes = xrealloc_array(nodes, capacity, capacity * 2, sizeof(*nodes));
				capacity *= 2;
			}
			child = count++;
			nodes[child] = (struct word_node){ .byte = *s, .next = nodes[pos].child };
			nodes[pos].child = child;
		}
		pos = child;
	}
	struct string *old = nodes[pos].replacement;
	nodes[pos].replacement = string_ref(to);
	if (old)
		free_string(old);
}

static struct string *match_word(const char *src, const char **end)
{
	if (!nodes)
		return NULL;
	struct string *best = NULL;
	size_t pos = 0;
	for (const char *s = src; *s; s++) {
		pos = find_child(pos, (unsigned char)*s);
		if (!pos)
			break;
		if (nodes[pos].replacement) {
			best = nodes[pos].replacement;
			*end = s + 1;
		}
	}
	return best;
}

static struct string *exact_word(struct string *text)
{
	if (!text || !text->size)
		return NULL;
	const char *end;
	struct string *match = match_word(text->text, &end);
	return match && !*end ? match : NULL;
}

static bool ReplaceText_WordExists(struct string *text)
{
	return exact_word(text) != NULL;
}

static void ReplaceText_ReplaceTextExact(struct string **text)
{
	struct string *match = text ? exact_word(*text) : NULL;
	if (match) {
		free_string(*text);
		*text = string_ref(match);
	}
}

static void ReplaceText_ReplaceText(struct string **text)
{
	if (!nodes || !text || !*text)
		return;
	const char *start = (*text)->text;
	struct string *out = NULL;
	for (const char *s = start; *s;) {
		const char *end;
		struct string *match = match_word(s, &end);
		if (!match) {
			s = sjis_skip_char(s);
			continue;
		}
		if (!out)
			out = make_string(start, s - start);
		else
			string_append_cstr(&out, start, s - start);
		string_append(&out, match);
		start = s = end;
	}
	if (out) {
		string_append_cstr(&out, start, strlen(start));
		free_string(*text);
		*text = out;
	}
}

HLL_LIBRARY(ReplaceText,
	    HLL_EXPORT(_ModuleFini, ReplaceText_ModuleFini),
	    HLL_EXPORT(AddReplacement, ReplaceText_AddReplacement),
	    HLL_EXPORT(ReplaceText, ReplaceText_ReplaceText),
	    HLL_EXPORT(ReplaceTextExact, ReplaceText_ReplaceTextExact),
	    HLL_EXPORT(WordExists, ReplaceText_WordExists));

from django import template
from tms.presentation import msg as translate

register=template.Library()

@register.simple_tag
def msg(key, **params):
    return translate(key, **params)

@register.filter
def msg_default(value,key):
    return value or translate(key)

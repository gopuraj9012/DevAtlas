<!--#include file="includes/common.inc"-->
<% pageTitle = "Thanks" %>
<!--#include file="includes/header.inc"-->
<p class="thanks">Thanks, <%= Server.HTMLEncode(Session("User")) %>. Topic: <%= Session("LastTopic") %>.</p>
<!--#include file="includes/footer.inc"-->

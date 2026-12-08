<%@ Language="VBScript" %>
<% Option Explicit %>
<!--#include file="includes/common.inc"-->
<%
pageTitle = "Home"
Dim items, i, total
items = Array("Tea", "Coffee", "Cake")
total = 0
For i = 0 To UBound(items)
    total = total + Len(items(i))
Next
%>
<!--#include file="includes/header.inc"-->
<h1><%= Greeting(Request.QueryString("name")) %></h1>
<ul>
<% For i = 0 To UBound(items) %>
  <li class="<% If i Mod 2 = 0 Then Response.Write "even" Else Response.Write "odd" %>"><%= items(i) %></li>
<% Next %>
</ul>
<p>Letters: <%= total %>; shipping <%= FormatPrice(SHIPPING) %>; <%= UCase(Left("welcome", 4)) %>; <%= Replace("a-b-c", "-", "+") %></p>
<!--#include file="includes/footer.inc"-->

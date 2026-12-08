<!--#include virtual="/includes/common.inc"-->
<% RequireLogin %>
<% Class Counter
    Private count_
    Private Sub Class_Initialize()
        count_ = 0
    End Sub
    Public Sub Add(n)
        count_ = count_ + n
    End Sub
    Public Property Get Total()
        Total = count_
    End Property
End Class
Dim c
Set c = New Counter
c.Add 2
c.Add 3
%>
<p>Report for <%= Session("User") %>: <%= c.Total %></p>
